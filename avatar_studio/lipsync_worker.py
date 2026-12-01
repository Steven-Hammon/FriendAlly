"""Lip-sync worker (V2 avatar, layer 2): MuseTalk 1.5 draws the talking mouth onto the friend's idle frames.

Runs in the video venv as its own process; the main app talks to it over a local WebSocket:

    .venv-video\\Scripts\\python avatar_studio\\lipsync_worker.py --port 8766

Commands (JSON text messages from the app):
    {"cmd": "load", "folder": "<characters/id>"}          prepare (once, cached) + load that friend's idle video
    {"cmd": "speak", "turn": t, "seq": k, "start_frame": f, "sample_rate": 24000, "pcm": "<base64 int16>",
     "text": "the sentence, exactly as spoken", "sentence": n, "part": i}   (text: MuseTalk doesn't use it;
                                                          a thinking sound is sentence -1)
    {"cmd": "cancel", "turn": t}                          drop everything for that turn (barge-in)
    {"cmd": "look", "look": {...}}                         how the mouth is graded / blended (mouth_look.py)
    {"cmd": "preview", "id": n, "look": {...}, "frame": k, "show_area": bool, "sample_rate": sr, "pcm": "..."}
                                                          -> {"event": "preview", "id": n, "jpeg": "<base64>"}
Replies: JSON events ({"event": "ready"|"progress"|"error"|"done", ...}) and binary frame messages:
    4-byte big-endian header length + JSON header {"turn","seq","i","frame"} + JPEG bytes (the full frame).

Differences from MuseTalk's realtime demo: no ping-pong (our idle loop is already seamless, so frame numbers
must match the browser's looping video), audio comes from memory, and face landmarks come from the
`face-alignment` package instead of mmpose/DWPose (same 68-point layout; avoids mmcv on Windows).
"""
import argparse
import asyncio
import base64
import contextlib
import json
import math
import os
import struct
import sys
import time
from pathlib import Path

import mouth_look as ML

os.environ.setdefault("HF_HUB_VERBOSITY", "error")          # no "unauthenticated requests" chatter
os.environ.setdefault("TQDM_DISABLE", "1")                  # no "Loading weights" progress bars in the console
import warnings                                             # noqa: E402
warnings.filterwarnings("ignore", message=r".*local_dir_use_symlinks.*")

HERE = Path(__file__).resolve().parent
MUSETALK = HERE / "MuseTalk"
PREP_VERSION = 5            # 2: smoothed boxes; 3: stylised faces use the face box; 4: mouth zone, 2 stages;
                            # 5: the smoothing is part of every cache name
DETECT_VERSION = 1
LANDMARK_SHARE = 0.6       # landmarks usable on at least this share of frames -> use them
# Settings > Lip-sync > Advanced (the defaults are what Fast / Full were tuned with)
OPTIONS = {"upscale": "lanczos",    # enlarging the 256 px face on close-ups: lanczos / cubic / linear
           "jpeg_quality": 95,      # frames sent to the window (100: 4x the size for no visible gain)
           "smooth_position": 20,   # face-position smoothing over this many frames (preparation)
           "smooth_size": 20}       # face-size smoothing over this many frames (preparation)
# MuseTalk hears 2 audio frames before and after each mouth frame: that's what it was trained on. Wider windows
# (tried as a setting) made a damped, barely moving mouth (measured 18-35% less movement at 3-4).
AUDIO_CONTEXT = 2
UPSCALE = {"cubic": 2, "lanczos": 4, "linear": 1}         # cv2.INTER_CUBIC / INTER_LANCZOS4 / INTER_LINEAR
# Where a human mouth sits in MuseTalk's face crop (measured on a real face: 0.378, 0.704, 1.37): mouth width /
# crop width, the mouth centre's height in the crop, crop height / width. A marked mouth zone is placed the
# same way, so MuseTalk draws lips at the character's own mouth size and position.
MOUTH_W_RATIO, MOUTH_Y_RATIO, CROP_ASPECT = 0.38, 0.70, 1.37


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class LipSync:
    def __init__(self, batch_size=8, decoder="fast", lip_fps=0, options=None):
        import torch
        from transformers import WhisperModel
        os.chdir(MUSETALK)                                   # MuseTalk uses ./models/... paths
        sys.path.insert(0, str(MUSETALK))
        from musetalk.utils.utils import load_all_model
        self._vae_to_safetensors()
        from musetalk.utils.audio_processor import AudioProcessor
        self.torch = torch
        self.device = torch.device("cuda")
        t0 = time.perf_counter()
        self.vae, self.unet, self.pe = load_all_model(unet_model_path="models/musetalkV15/unet.pth",
                                                      vae_type="sd-vae",
                                                      unet_config="models/musetalkV15/musetalk.json",
                                                      device=self.device)
        self.pe = self.pe.half().to(self.device)
        self.vae.vae = self.vae.vae.half().to(self.device)
        self.unet.model = self.unet.model.half().to(self.device)
        self.dtype = self.unet.model.dtype
        self.timesteps = torch.tensor([0], device=self.device)
        self.audio = AudioProcessor(feature_extractor_path="models/whisper")
        self.whisper = WhisperModel.from_pretrained("models/whisper").to(self.device, self.dtype).eval()
        self.whisper.requires_grad_(False)
        self.batch_size = batch_size
        self.opt = {**OPTIONS, **{k: v for k, v in (options or {}).items() if k in OPTIONS}}
        self.lip_fps = float(lip_fps or 0)  # mouth frames per second (0 = the video's own rate)
        self.speed = None            # mouth frames a second this card really makes (measured; see measured())
        self.auto_fps = None         # with lip_fps 0: the rate it can keep up with (None = the video's rate)
        self.last_cached = False     # the last frames_for came from face_cache (not a speed measurement)
        self.avatar = None
        self.cancelled = set()
        self.latest_turn = -1             # requests for older turns are stale
        self.feature_cache = {}      # audio hash -> whisper chunks (thinking sounds repeat: analyse them once)
        self.face_cache = {}         # audio hash -> pre-generated faces for repeating clips (thinking sounds)
        self.color_fix = None        # per-video LAB correction: MuseTalk's mouth comes out darker and redder
        self.look = ML.clean({})     # user's grading / blend settings for the loaded video
        self.preview_faces = {}      # (audio hash, frame) -> generated face, so preview sliders are instant
        # The full SD VAE decode is ~42 ms/frame on an RTX 3060 (too slow for 24 fps); TAESD is ~3.4 ms/frame
        # and nearly identical on the mouth region (mean diff ~4/255). "full" = original quality (4090).
        self.tiny = None
        if decoder == "fast":
            from diffusers import AutoencoderTiny
            self.tiny = AutoencoderTiny.from_pretrained("madebyollin/taesd", torch_dtype=torch.float16).to(
                self.device).eval()
        self._warm_up()
        self.release()
        log(f"models loaded + warmed up in {time.perf_counter() - t0:.1f}s (decoder: {decoder})")

    def release(self):
        """Give back graphics memory PyTorch keeps after loading / preparing. Loading the models and preparing a
        face briefly need much more than talking does, and PyTorch would otherwise hold on to it: measured on
        an RTX 3060, the full decoder kept 8.8 GB reserved while talking needs 4.6 GB (fast: 3.1 -> 2.6 GB)."""
        import gc
        gc.collect()
        self.torch.cuda.empty_cache()

    @staticmethod
    def _vae_to_safetensors():
        """MuseTalk's sd-vae ships as an old pickle (.bin): diffusers then prints "no file named
        diffusion_pytorch_model.safetensors" and "Defaulting to unsafe serialization" on every start. Convert it
        once; afterwards it loads the safetensors file quietly."""
        d = MUSETALK / "models" / "sd-vae"
        if (d / "diffusion_pytorch_model.bin").exists() and not (d / "diffusion_pytorch_model.safetensors").exists():
            try:
                from diffusers import AutoencoderKL
                AutoencoderKL.from_pretrained(str(d)).save_pretrained(str(d), safe_serialization=True)
                log("converted the face VAE to safetensors (one time)")
            except Exception as e:
                log(f"could not convert the face VAE to safetensors: {e}")

    def _warm_up(self):
        """The very first batch is ~30 s slower (CUDA kernel selection); pay that at startup, not mid-sentence."""
        import numpy as np
        torch = self.torch
        silence = np.zeros(16000, np.float32)
        feats = self.audio.feature_extractor(silence, return_tensors="pt", sampling_rate=16000).input_features
        chunks = self.audio.get_whisper_chunk([feats.to(self.dtype)], self.device, self.dtype, self.whisper,
                                              len(silence), fps=24)
        lat = torch.randn(self.batch_size, 8, 32, 32, device=self.device, dtype=self.dtype)
        with torch.no_grad():
            for _ in range(2):
                pred = self.unet.model(lat, self.timesteps,
                                       encoder_hidden_states=self.pe(chunks[:self.batch_size].to(self.device))).sample
                self._decode(pred)

    def _decode(self, pred):
        """Latents -> BGR uint8 face crops (256x256)."""
        if self.tiny is None:
            return self.vae.decode_latents(pred.to(self.vae.vae.dtype))
        img = self.tiny.decode(pred.to(self.torch.float16)).sample          # TAESD takes scaled latents as-is
        img = ((img.float().clamp(-1, 1) + 1) * 127.5).round().byte().permute(0, 2, 3, 1).cpu().numpy()
        return img[..., ::-1]

    # ---- per-video preparation (cached next to the video, in characters/<id>/lipsync/<video hash>/) ---------
    def load_avatar(self, folder, progress=lambda *a: None, video=None, look=None):
        """Build + commit in one go (tests). The worker builds without holding up talking, then commits."""
        return self.commit(*self.build_avatar(folder, progress, video, look))

    def build_avatar(self, folder, progress=lambda *a: None, video=None, look=None):
        """Stage 1 (cached per video): find the face in every frame. Stage 2 (cached per crop plan): choose
        MuseTalk's face crop per frame (landmarks, the face detector's box, or a mouth zone the user marked),
        smooth it, and encode the crops. Marking a new zone only redoes stage 2. Runs while the current face
        keeps talking; nothing here touches the live avatar."""
        import hashlib
        import numpy as np
        torch = self.torch
        folder = Path(folder)
        video = Path(video) if video else folder / "idle.mp4"
        look = ML.clean(look)
        zone, size = look["zone"], look["mouth_size"]
        # One prepared face per video (keyed by content), so switching between saved videos is instant.
        digest = hashlib.sha1(video.read_bytes()).hexdigest()[:16]
        root = folder / "lipsync" / digest
        t_read = time.perf_counter()
        frames, fps = self._read_video(video)
        log(f"read {len(frames)} frames of {video.name} in {time.perf_counter() - t_read:.1f}s")
        detect = self._detection(frames, root, progress)
        sp, ss = int(self.opt["smooth_position"]), int(self.opt["smooth_size"])
        plan = ("zone-" + hashlib.sha1(json.dumps(zone, sort_keys=True).encode()).hexdigest()[:8] if zone
                else "auto") + (f"-x{size:.2f}" if abs(size - 1) > 1e-3 else "") + f"-s{sp}-{ss}"
        cache = root / plan
        stamp = {"version": PREP_VERSION, "plan": plan, "frames": len(frames)}
        meta_file = cache / "meta.json"
        if meta_file.exists() and json.loads(meta_file.read_text()).get("stamp") == stamp:
            latents = torch.load(cache / "latents.pt")
            coords = json.loads((cache / "coords.json").read_text())
            boxes = json.loads((cache / "crop_boxes.json").read_text())
            mouths = json.loads((cache / "mouth.json").read_text())
            with np.load(cache / "masks.npz") as z:
                masks = [z[f"m{i}"] for i in range(len(z.files))]
        else:
            raw, mouths, how = crop_plan(detect, zone, frames[0].shape, size)
            log(f"face prep: {how}")
            # Per-frame boxes jitter by a pixel or two, and every jitter re-samples the 256 px face: the mouth
            # shimmers. Smooth the box centre and size over neighbouring frames (the video loops, so wrap).
            coords = smooth_boxes(raw, frames[0].shape, sp, ss)
            mouths = smooth_points(mouths, 3)
            with self._cudnn_off():
                latents, boxes, masks = self._encode(frames, coords, progress)
            cache.mkdir(parents=True, exist_ok=True)
            torch.save(latents, cache / "latents.pt")
            (cache / "coords.json").write_text(json.dumps(coords))
            (cache / "crop_boxes.json").write_text(json.dumps(boxes))
            (cache / "mouth.json").write_text(json.dumps(mouths))
            np.savez_compressed(cache / "masks.npz", **{f"m{i}": m for i, m in enumerate(masks)})  # sizes vary
            meta_file.write_text(json.dumps({"stamp": stamp, "frames": len(frames), "fps": fps}))
        h, w = frames[0].shape[:2]
        av = {"folder": str(folder), "video": str(video), "frames": frames, "fps": fps, "latents": latents,
              "coords": coords, "boxes": boxes, "masks": masks, "mouths": mouths, "det": detect["det"],
              "stylised": bool(detect["share"] < LANDMARK_SHARE), "w": w, "h": h, "zone": bool(zone)}
        fix = self._fit_color(av)
        self.set_look(look, av, apply=False)
        return av, fix, look

    def commit(self, av, fix, look):
        """Swap the newly built face in (quick; the worker holds the GPU lock around this)."""
        import numpy as np
        self.avatar, self.color_fix, self.look = av, fix, look
        self.face_cache, self.preview_faces = {}, {}
        # One silent pass through the real path: the first real sentence was ~2x slower without it.
        for _ in self.frames_for(np.zeros(16000 * 2, np.float32), turn=-1, start_frame=0):
            pass
        # ...and a timed one, so the first reply already uses a rate this card can keep up with
        t0, n = time.perf_counter(), sum(1 for _ in self.frames_for(np.zeros(int(16000 * 1.5), np.float32),
                                                                    turn=-1, start_frame=0))
        self.measured(n, time.perf_counter() - t0)
        self.release()
        return {"frames": len(av["frames"]), "fps": av["fps"], "w": av["w"], "h": av["h"],
                "stylised": av["stylised"], "zone": av["zone"]}

    @staticmethod
    def _read_video(path):
        import cv2
        cap = cv2.VideoCapture(str(path))
        fps = cap.get(cv2.CAP_PROP_FPS) or 24
        frames = []
        while True:
            ok, f = cap.read()
            if not ok:
                break
            frames.append(f)
        cap.release()
        return frames, float(fps)

    @contextlib.contextmanager
    def _cudnn_off(self):
        """face-alignment switches cuDNN 'benchmark' mode on for the whole process (and again on every detection).
        With it on, every new input shape is re-tuned first: ~78 s before the first prep frame, and ~26 s for
        every new batch size while talking afterwards (lips 1-3 fps until each size had been seen). Keep it off."""
        cudnn = type(self.torch.backends.cudnn)
        saved = cudnn.__dict__["benchmark"]
        cudnn.benchmark = property(lambda s: False, lambda s, v: None)       # ignore its "benchmark = True"
        try:
            yield
        finally:
            cudnn.benchmark = saved
            self.torch.backends.cudnn.benchmark = False

    def _detection(self, frames, root, progress):
        """Face detector box + 68 landmarks for every frame (cached as detect.json). The landmark model only
        knows human proportions: on stylised faces (big eyes, tiny low mouth) its points scatter, so each
        frame's landmarks are sanity-checked against the detector's box."""
        import cv2
        import face_alignment
        f = root / "detect.json"
        if f.exists():
            d = json.loads(f.read_text())
            if d.get("version") == DETECT_VERSION and len(d["det"]) == len(frames):
                return d
        progress("finding the face", 0)
        t0 = time.perf_counter()
        with self._cudnn_off():
            fa = face_alignment.FaceAlignment(face_alignment.LandmarksType.TWO_D, device="cuda",
                                              compile=False)   # torch.compile needs Triton (not on Windows)
            dets, lm_crops, lm_mouths, sane, det = [], [], [], [], None
            for i, frame in enumerate(frames):
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                faces = fa.face_detector.detect_from_image(rgb.copy())
                if len(faces):
                    det = [float(v) for v in max(faces, key=lambda x: x[4])[:4]]
                if det is None:
                    raise RuntimeError(f"no face found in video frame {i}")
                lms = fa.get_landmarks_from_image(rgb, detected_faces=[det])
                lm = lms[0] if lms else None
                ok = lm is not None and landmarks_sane(lm, det)
                dets.append(det)
                sane.append(ok)
                lm_crops.append(landmark_crop(lm, frame.shape) if ok else None)
                lm_mouths.append([float(v) for v in lm[48:68].mean(0)] if ok else None)
                progress("finding the face", int(100 * (i + 1) / len(frames)))
                if i == 0:
                    log(f"face prep: first frame {time.perf_counter() - t0:.1f}s after start")
            fa = None
            self.torch.cuda.empty_cache()
        d = {"version": DETECT_VERSION, "det": dets, "lm_crops": lm_crops, "lm_mouths": lm_mouths,
             "share": float(sum(sane) / len(sane))}
        root.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d))
        log(f"face prep: found the face in {len(frames)} frames in {time.perf_counter() - t0:.1f}s; landmarks "
            f"usable on {d['share']:.0%}")
        return d

    def _encode(self, frames, coords, progress):
        """MuseTalk's prepare_material for each crop: VAE latents and the face-parsing blend mask."""
        import cv2
        from musetalk.utils.blending import get_image_prepare_material
        from musetalk.utils.face_parsing import FaceParsing
        # The face-parsing weights (MuseTalk's own download) use PyTorch's legacy .tar format, which torch>=2.6
        # refuses by default; allow it just while these known files load.
        orig_load = self.torch.load
        self.torch.load = lambda *a, **k: orig_load(*a, **{"weights_only": False, **k})
        try:
            fp = FaceParsing(left_cheek_width=90, right_cheek_width=90)
        finally:
            self.torch.load = orig_load
        latents, boxes, masks = [], [], []
        for i, (frame, (x1, y1, x2, y2)) in enumerate(zip(frames, coords)):
            crop = cv2.resize(frame[y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
            latents.append(self.vae.get_latents_for_unet(crop).cpu())
            mask, box = get_image_prepare_material(frame, [x1, y1, x2, y2], fp=fp, mode="jaw")
            boxes.append([int(v) for v in box])
            masks.append(mask)
            progress("preparing the mouth", int(100 * (i + 1) / len(frames)))
        fp = None
        self.torch.cuda.empty_cache()
        return latents, boxes, masks

    def frame_info(self, k):
        """A plain video frame + the detected face box (Settings: marking the mouth zone)."""
        import cv2
        av = self.avatar
        k = int(k) % len(av["frames"])
        return cv2.imencode(".jpg", av["frames"][k], [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes(), av["det"][k]

    def _fit_color(self, av=None):
        """MuseTalk's generated lower face is consistently darker and more saturated (redder) than the video it
        came from (measured: ~-10 brightness, ~+8 saturation even with the mouth closed). Measure that once per
        idle video on silent (closed-mouth) frames and return a LAB mean/contrast correction for every frame."""
        import cv2
        import numpy as np
        av = av or self.avatar
        gen, ori = [], []
        for i, k, face in self.faces_for(np.zeros(16000 * 2, np.float32), -1, 0, av=av):
            x1, y1, x2, y2 = av["coords"][k]
            crop = cv2.resize(av["frames"][k][y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
            gen.append(cv2.cvtColor(np.ascontiguousarray(face[128:]).astype(np.uint8), cv2.COLOR_BGR2LAB))
            ori.append(cv2.cvtColor(crop[128:], cv2.COLOR_BGR2LAB))      # only the lower half is generated
        g = np.concatenate([x.reshape(-1, 3) for x in gen]).astype(np.float32)
        o = np.concatenate([x.reshape(-1, 3) for x in ori]).astype(np.float32)
        scale = np.clip(o.std(0) / np.maximum(g.std(0), 1e-3), 0.7, 1.3)
        g2 = (g - g.mean(0)) * scale + o.mean(0)
        # Lips: MuseTalk paints them redder and darker than the video's. Compare the reddest pixels (lips) above
        # the typical skin redness, and match their redness and brightness separately from the skin.
        med = float(np.median(o[:, 1]))
        po, pg = float(np.percentile(o[:, 1], 97)), float(np.percentile(g2[:, 1], 97))
        red_k = float(np.clip((po - med) / max(pg - med, 1.0), 0.5, 1.2))
        lips_o, lips_g = o[o[:, 1] >= np.percentile(o[:, 1], 92)], g2[g2[:, 1] >= np.percentile(g2[:, 1], 92)]
        lip_dl = float(np.clip(lips_o[:, 0].mean() - lips_g[:, 0].mean(), -25, 25))
        fix = (g.mean(0), scale, o.mean(0), med, pg, red_k, lip_dl)
        log(f"mouth colour correction (LAB): shift {(o.mean(0) - g.mean(0)).round(1)}, contrast {scale.round(2)}, "
            f"lip redness x{red_k:.2f}, lip brightness {lip_dl:+.1f}")
        return fix

    def set_look(self, look, av=None, apply=True):
        """New grading / blend settings: rebuild every frame's blend mask (a fraction of a second)."""
        look = ML.clean(look)
        av = av or self.avatar
        if av is not None:
            av["blend"] = [ML.blend_mask(look, av["masks"][k], av["coords"][k], av["boxes"][k], av["mouths"][k])
                           for k in range(len(av["frames"]))]
        if apply:
            self.look = look

    def preview(self, look, pcm16k, k, show_area):
        """One composed frame with a mouth from a sample sentence (the most open moment), cropped around the
        face: video | generated mouth (| blend area)."""
        import hashlib
        import cv2
        import numpy as np
        from musetalk.utils.blending import get_image_blending
        av, torch = self.avatar, self.torch
        k = int(k) % len(av["frames"])
        key = (hashlib.sha1(pcm16k.tobytes()).hexdigest(), k)
        face = self.preview_faces.get(key)
        if face is None:
            torch.backends.cudnn.benchmark = False
            chunks = self.audio_chunks(pcm16k, av["fps"], cache=True)
            energy = [float(np.abs(pcm16k[int(i / av["fps"] * 16000):int((i + 1) / av["fps"] * 16000)]).mean())
                      for i in range(len(chunks))]
            i = int(np.argmax(energy))
            with torch.no_grad():
                pred = self.unet.model(av["latents"][k].to(self.device, self.dtype), self.timesteps,
                                       encoder_hidden_states=self.pe(chunks[i:i + 1].to(self.device))).sample
                face = self._decode(pred)[0].copy()
            self.preview_faces[key] = face
        draw = ML.clean_zone((look or {}).get("zone_draw"))          # sliders being moved, not applied yet
        try:
            size_draw = min(3.0, max(0.1, float((look or {}).get("size_draw"))))
        except (TypeError, ValueError):
            size_draw = None
        look = ML.clean(look)
        mask = ML.blend_mask(look, av["masks"][k], av["coords"][k], av["boxes"][k], av["mouths"][k])
        x1, y1, x2, y2 = av["coords"][k]
        g = cv2.resize(ML.grade(face, look, self.color_fix), (x2 - x1, y2 - y1))
        moved = ML.mouth_move(look, av["det"][k])
        g = ML.slide(g, *moved)                      # Mouth left/right, up/down: the mouth moves inside the blend
        out = get_image_blending(av["frames"][k], g, [x1, y1, x2, y2], mask, av["boxes"][k])
        xs, ys, xe, ye = av["boxes"][k]
        pad_x, pad_y = (xe - xs) // 6, (ye - ys) // 6
        cx1, cy1 = max(0, xs - pad_x), max(0, ys - pad_y)
        cx2, cy2 = min(av["w"], xe + pad_x), min(av["h"], ye + pad_y)
        plain = av["frames"][k].copy()
        zone = draw or look["zone"]
        size = size_draw or look["mouth_size"]
        if zone:                                    # green: her mouth, on this frame's detected face box
            fx1, fy1, fx2, fy2 = av["det"][k]
            fw, fh = fx2 - fx1, fy2 - fy1
            zx1, zy1 = fx1 + zone["left"] * fw, fy1 + zone["top"] * fh
            zx2, zy2 = fx1 + zone["right"] * fw, fy1 + zone["bottom"] * fh
            cv2.rectangle(plain, (int(zx1), int(zy1)), (int(zx2), int(zy2)), (40, 200, 40), 2)
            mx, my, mw, mh = (zx1 + zx2) / 2, (zy1 + zy2) / 2, (zx2 - zx1), (zy2 - zy1)
        else:                                       # automatic: the mouth MuseTalk found (its crop's share)
            x1, y1, x2, y2 = av["coords"][k]
            mx, my = av["mouths"][k]
            mw = MOUTH_W_RATIO * (x2 - x1) / max(look["mouth_size"], 0.1)
            mh = mw * 0.4
        # yellow: the mouth MuseTalk will draw = her mouth x Mouth size (what Apply would make)
        dw, dh = mw * size / 2, mh * size / 2
        cv2.rectangle(plain, (int(mx - dw), int(my - dh)), (int(mx + dw), int(my + dh)), (0, 200, 255), 2)
        panels = [plain[cy1:cy2, cx1:cx2], out[cy1:cy2, cx1:cx2]]
        if show_area:
            panels.append(ML.show_area(out, mask, av["boxes"][k], av["mouths"][k], moved)[cy1:cy2, cx1:cx2])
        sheet = np.hstack([np.pad(pn, ((0, 0), (0, 4), (0, 0)), constant_values=255) for pn in panels])[:, :-4]
        scale = min(1.0, 900 / sheet.shape[1])
        if scale < 1:
            sheet = cv2.resize(sheet, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()

    # ---- talking -------------------------------------------------------------------------------------------
    def audio_chunks(self, pcm16k, fps, cache=None):
        """Whisper features per video frame. Whisper always encodes a 30 s window (~0.3 s even for a 0.5 s
        'hmm'), so repeated sounds are cached by content."""
        import hashlib
        key = (hashlib.sha1(pcm16k.tobytes()).hexdigest(), fps)
        hit = self.feature_cache.get(key)
        if hit is not None:
            return hit
        feats = self.audio.feature_extractor(pcm16k, return_tensors="pt", sampling_rate=16000).input_features
        chunks = self.audio.get_whisper_chunk([feats.to(self.dtype)], self.device, self.dtype, self.whisper,
                                              len(pcm16k), fps=fps,
                                              audio_padding_length_left=AUDIO_CONTEXT,
                                              audio_padding_length_right=AUDIO_CONTEXT)
        if cache or len(pcm16k) < 16000 * 2.5:          # short clips (thinking sounds) are worth keeping
            self.feature_cache[key] = chunks
        return chunks

    def stale(self, turn):
        return turn in self.cancelled or 0 <= turn < self.latest_turn

    def faces_for(self, pcm16k, turn, start_frame, av=None):
        """Yields (i, idle_frame_index, 256x256 BGR face) — the GPU part."""
        torch, av = self.torch, av or self.avatar
        fps, n = av["fps"], len(av["frames"])
        torch.backends.cudnn.benchmark = False              # see _cudnn_off: re-tuning per batch size costs ~26 s
        rate = self.rate(av)
        chunks = self.audio_chunks(pcm16k, rate)            # one audio window per mouth frame
        total = len(chunks)
        for b in range(0, total, self.batch_size):
            if self.stale(turn):
                return
            # mouth frame j is shown at j / rate seconds: on the video frame that is on screen then
            idx = [(start_frame + round(j * fps / rate)) % n for j in range(b, min(total, b + self.batch_size))]
            with torch.no_grad():
                audio_batch = self.pe(chunks[b:b + len(idx)].to(self.device))
                latent_batch = torch.cat([av["latents"][k] for k in idx], dim=0).to(self.device, self.dtype)
                pred = self.unet.model(latent_batch, self.timesteps, encoder_hidden_states=audio_batch).sample
                faces = self._decode(pred)
            for j, (k, face) in enumerate(zip(idx, faces)):
                yield b + j, k, face

    def rate(self, av=None):
        """Mouth frames per second: the chosen rate (e.g. 15 leaves time for the full decoder), or with "Same as
        the video" the video's rate, stepped down (20, 15, 12) while this card can't make that many a second:
        the app drops mouth frames that arrive after their sound, so a steady 15 beats a 24 that stops."""
        fps = (av or self.avatar)["fps"]
        if self.lip_fps:
            return min(fps, self.lip_fps)
        return min(fps, self.auto_fps or fps)

    def measured(self, frames, secs):
        """Learn how many mouth frames a second this card really makes (whole chunks: the voice analysis, the
        GPU and the blending), and choose the rate for the next chunks with room to spare (other programs
        share the card)."""
        if frames < 16 or secs <= 0 or self.avatar is None:
            return
        s = frames / secs
        self.speed = s if self.speed is None else 0.6 * self.speed + 0.4 * s
        if self.lip_fps:
            return
        fps = self.avatar["fps"]
        steps = [fps] + [r for r in (20, 15, 12) if r < fps]          # highest first
        cur = self.rate()
        if cur > 0.9 * self.speed:                                   # falling behind: down to what fits
            new = next((r for r in steps if r <= 0.85 * self.speed), steps[-1])
        else:                                                        # well ahead: one step up
            higher = [r for r in steps if r > cur]
            new = higher[-1] if higher and higher[-1] <= 0.8 * self.speed else cur
        if new != cur:
            self.auto_fps = new
            log(f"mouth frames per second {cur:g} -> {new:g} (this card makes about {self.speed:.1f} a second)")

    def compose(self, k, face):
        """Blend a generated face onto idle frame k and JPEG it — the cheap CPU part."""
        import cv2
        import numpy as np
        from musetalk.utils.blending import get_image_blending
        av = self.avatar
        x1, y1, x2, y2 = av["coords"][k]
        size = (x2 - x1, y2 - y1)
        # bicubic when enlarging the 256 px face (close-ups): visibly sharper than bilinear, ~0.3 ms
        face = cv2.resize(ML.grade(face, self.look, self.color_fix), size,
                          interpolation=UPSCALE.get(self.opt["upscale"], 2) if size[0] > 256 else cv2.INTER_AREA)
        face = ML.slide(face, *ML.mouth_move(self.look, av["det"][k]))   # the mouth where the blue dot is
        out = get_image_blending(av["frames"][k], face, [x1, y1, x2, y2], av["blend"][k], av["boxes"][k])
        return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, int(self.opt["jpeg_quality"])])[1].tobytes()

    def prime(self, pcm16k):
        """Pre-generate the mouth for a clip that repeats (thinking sounds): later playback needs no GPU."""
        import hashlib
        key = (hashlib.sha1(pcm16k.tobytes()).hexdigest(), self.rate())     # faces are made at one rate
        if key not in self.face_cache:
            self.face_cache[key] = [face.copy() for _, _, face in self.faces_for(pcm16k, -1, 0)]
        return key

    def frames_for(self, pcm16k, turn, start_frame):
        """Yields (i, frame_index, jpeg_bytes) for each video frame of this audio chunk."""
        import hashlib
        n = len(self.avatar["frames"])
        cached = self.face_cache.get((hashlib.sha1(pcm16k.tobytes()).hexdigest(), self.rate()))
        self.last_cached = cached is not None
        if cached is not None:           # pre-generated mouth (made from nearby idle poses) blended onto frame k
            for i, face in enumerate(cached):
                if self.stale(turn):
                    return
                k = (start_frame + round(i * self.avatar["fps"] / self.rate())) % n
                yield i, k, self.compose(k, face)
            return
        for i, k, face in self.faces_for(pcm16k, turn, start_frame):
            if self.stale(turn):
                return
            yield i, k, self.compose(k, face)

def crop_plan(detect, zone, shape, size=1.0, shift=0.0):
    """Per-frame MuseTalk crop + mouth centre: from a marked zone, the landmarks, or the face box. size scales
    the crop around the mouth: MuseTalk draws the mouth at a fixed share of its crop, so a bigger crop = a
    bigger mouth. shift (Mouth height) moves the crop down / up by a share of its height, so MuseTalk's mouth
    lands higher / lower on her face (the mouth centre for blending stays where her mouth is)."""
    raw, mouths, how = _crop_plan(detect, zone, shape)
    if abs(size - 1) > 1e-3:
        raw = [scale_crop(b, m, size, shape) for b, m in zip(raw, mouths)]
        how += f"; mouth size x{size:.2f}"
    if abs(shift) > 1e-3:
        raw = [shift_crop(b, shift, shape) for b in raw]
        how += f"; mouth height {shift:+.2f}"
    return raw, mouths, how


def shift_crop(box, shift, shape):
    """+shift: the crop moves up by that share of its height, so the mouth MuseTalk draws in it moves up too."""
    x1, y1, x2, y2 = box
    d = shift * (y2 - y1)
    H = shape[0]
    d = min(d, y1) if d > 0 else max(d, y2 - H)        # stay inside the frame
    return [x1, int(round(y1 - d)), x2, int(round(y2 - d))]


def scale_crop(box, mouth, size, shape):
    x1, y1, x2, y2 = box
    mx, my = mouth
    rx, ry = (mx - x1) / max(x2 - x1, 1), (my - y1) / max(y2 - y1, 1)
    w, h = max(16.0, (x2 - x1) * size), max(16.0 * CROP_ASPECT, (y2 - y1) * size)   # tiny mouths: keep a crop
    nx1, ny1 = mx - rx * w, my - ry * h
    H, W = shape[:2]
    return [int(max(0, nx1)), int(max(0, ny1)), int(min(W, nx1 + w)), int(min(H, ny1 + h))]


def _crop_plan(detect, zone, shape):
    H, W = shape[:2]
    if zone:
        raw, mouths = [], []
        for x1, y1, x2, y2 in detect["det"]:
            fw, fh = x2 - x1, y2 - y1
            cx, cy = x1 + zone["cx"] * fw, y1 + zone["cy"] * fh
            cw = max(16.0, zone["w"] * fw / MOUTH_W_RATIO)
            ch = cw * CROP_ASPECT
            top = cy - MOUTH_Y_RATIO * ch
            raw.append([int(max(0, cx - cw / 2)), int(max(0, top)), int(min(W, cx + cw / 2)), int(min(H, top + ch))])
            mouths.append([cx, cy])
        return raw, mouths, "using the mouth zone you marked (it follows the detected face)"
    if detect["share"] >= LANDMARK_SHARE:
        raw, mouths, prev = [], [], None
        for b, mo, det in zip(detect["lm_crops"], detect["lm_mouths"], detect["det"]):
            if b:
                prev = (b, mo)
            elif prev is None:
                bb = box_crop(det, shape)
                prev = (bb, ML.estimate_mouth(bb))
            raw.append(prev[0])
            mouths.append(prev[1])
        return raw, mouths, f"landmarks usable on {detect['share']:.0%} of frames"
    raw = [box_crop(d, shape) for d in detect["det"]]
    return raw, [ML.estimate_mouth(b) for b in raw], (
        f"stylised face (landmarks usable on only {detect['share']:.0%} of frames): using the face box; "
        f"mark the mouth zone in Settings > Lip-sync > Mouth look for a better fit")


def landmarks_sane(lm, det):
    """Do the 68 points look like a face inside the detector's box? (eyes above nose above mouth above chin,
    mouth near the middle)"""
    eyes_y, nose_y = lm[36:48, 1].mean(), lm[30, 1]
    mouth_x, mouth_y, chin_y = lm[48:68, 0].mean(), lm[48:68, 1].mean(), lm[8, 1]
    x1, y1, x2, y2 = det
    w = x2 - x1
    return bool(eyes_y < nose_y < mouth_y < chin_y and abs(mouth_x - (x1 + x2) / 2) < 0.2 * w
                and y1 - 0.1 * w < mouth_y < y2 + 0.1 * w)


def landmark_crop(lm, shape):
    """MuseTalk v1.5's face crop from landmarks: from as far above the nose bridge as the chin is below it,
    down to the chin + 10 px (extra_margin), across the landmarks' width."""
    import numpy as np
    lm = lm.astype(np.int32)
    half_face_y = lm[29][1]
    upper = max(0, half_face_y - (np.max(lm[:, 1]) - half_face_y))
    x1, x2 = max(0, int(np.min(lm[:, 0]))), int(np.max(lm[:, 0]))
    return [x1, int(upper), x2, int(min(np.max(lm[:, 1]) + 10, shape[0]))]


def box_crop(det, shape):
    """The same crop built from the face detector's box (brows to chin): the nose bridge sits ~45% down."""
    x1, y1, x2, y2 = det
    h = y2 - y1
    nose = y1 + 0.45 * h
    return [int(max(0, x1)), int(max(0, nose - (y2 - nose))), int(min(shape[1], x2)), int(min(shape[0], y2 + 10))]


def _circular_mean(values, window):
    import numpy as np
    v = np.asarray(values, np.float64)
    half = window // 2
    padded = np.concatenate([v[-half:], v, v[:half]]) if half and len(v) > window else v
    if not half or len(v) <= window:
        return v
    kernel = np.ones(window) / window
    return np.convolve(padded, kernel, mode="valid")


def smooth_boxes(boxes, shape, centre_window=5, size_window=9):
    """Centred moving average of box centre (5 frames) and size (9 frames); wraps because idle videos loop."""
    import numpy as np
    b = np.asarray(boxes, np.float64)
    cx, cy = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
    w, h = b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]
    cx, cy = _circular_mean(cx, centre_window), _circular_mean(cy, centre_window)
    w, h = _circular_mean(w, size_window), _circular_mean(h, size_window)
    H, W = shape[:2]
    out = []
    for x, y, ww, hh in zip(cx, cy, w, h):
        x1, y1 = int(round(max(0, x - ww / 2))), int(round(max(0, y - hh / 2)))
        x2, y2 = int(round(min(W, x + ww / 2))), int(round(min(H, y + hh / 2)))
        out.append([x1, y1, max(x2, x1 + 2), max(y2, y1 + 2)])
    return out


def smooth_points(points, window=3):
    import numpy as np
    p = np.asarray(points, np.float64)
    return [[float(x), float(y)] for x, y in zip(_circular_mean(p[:, 0], window), _circular_mean(p[:, 1], window))]


class Superseded(Exception):
    """A newer load request replaced this face preparation."""


def resample_to_16k(pcm, sr):
    import numpy as np
    audio = pcm.astype(np.float32) / 32768.0
    if sr == 16000:
        return audio
    n = int(len(audio) * 16000 / sr)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


async def serve(port, batch_size, decoder, lip_fps=0, options=None):
    import numpy as np
    import websockets
    loop = asyncio.get_running_loop()
    ls = await loop.run_in_executor(None, LipSync, batch_size, decoder, lip_fps, options)
    work = asyncio.Lock()                                   # one GPU job at a time, in order
    prep = asyncio.Lock()                                   # one face preparation at a time
    loads = {"gen": 0}                                      # newest load request wins

    async def handler(ws):
        log("app connected")

        async def send_event(**e):
            await ws.send(json.dumps(e))

        async def speak(m):
            asked = time.perf_counter()
            async with work:
                if ls.stale(m["turn"]) or ls.avatar is None:
                    await send_event(event="done", turn=m["turn"], seq=m["seq"], frames=0, seconds=0, fps=None,
                                     skipped=True)
                    return
                pcm = np.frombuffer(base64.b64decode(m["pcm"]), dtype=np.int16)
                audio = resample_to_16k(pcm, int(m.get("sample_rate", 24000)))
                t0 = time.perf_counter()
                q = asyncio.Queue()

                gen = {}

                def run():
                    try:
                        for item in ls.frames_for(audio, m["turn"], int(m["start_frame"])):
                            loop.call_soon_threadsafe(q.put_nowait, item)
                    except Exception as e:
                        loop.call_soon_threadsafe(q.put_nowait, e)
                    finally:
                        gen["s"] = time.perf_counter() - t0
                        loop.call_soon_threadsafe(q.put_nowait, None)

                fut = loop.run_in_executor(None, run)
                count, send_wait = 0, 0.0
                while True:
                    item = await q.get()
                    if item is None:
                        break
                    if isinstance(item, Exception):
                        await send_event(event="error", error=f"{type(item).__name__}: {item}")
                        break
                    i, k, jpg = item
                    head = json.dumps({"turn": m["turn"], "seq": m["seq"], "i": i, "frame": k,
                                       "t": round(i / ls.rate(), 4)}).encode()
                    s0 = time.perf_counter()
                    await ws.send(struct.pack(">I", len(head)) + head + jpg)
                    send_wait += time.perf_counter() - s0
                    count += 1
                await fut
                el = time.perf_counter() - t0
                if not ls.last_cached and not ls.stale(m["turn"]):
                    ls.measured(count, gen.get("s", el))          # the next chunks use a rate it keeps up with
                await send_event(event="done", turn=m["turn"], seq=m["seq"], frames=count,
                                 seconds=round(el, 2), fps=round(count / el, 1) if el else None,
                                 gen_s=round(gen.get("s", el), 2), send_wait_s=round(send_wait, 2),
                                 queued_s=round(t0 - asked, 2))

        async def load(m, gen):
            """Prepare without holding up talking (the current face keeps working), then swap it in. A newer
            load request stops this one at its next frame."""
            def prog(stage, pct):
                if gen != loads["gen"]:
                    raise Superseded()
                loop.call_soon_threadsafe(asyncio.ensure_future, send_event(event="progress", stage=stage, pct=pct))
            async with prep:
                t_prep = time.perf_counter()
                name = Path(m.get("video") or "idle.mp4").name
                try:
                    if gen != loads["gen"]:
                        raise Superseded()
                    log(f"lip-sync preparation running: {name}")
                    built = await loop.run_in_executor(None, ls.build_avatar, m["folder"], prog, m.get("video"),
                                                       m.get("look"))
                    async with work:
                        if gen != loads["gen"]:
                            raise Superseded()
                        info = await loop.run_in_executor(None, ls.commit, *built)
                    secs = int(time.perf_counter() - t_prep)
                    log(f"lip-sync preparation complete in {secs // 60}:{secs % 60:02d}: {name} is ready")
                    await send_event(event="ready", folder=m["folder"], lip_fps=ls.rate(), **info)
                except Superseded:
                    log("face preparation replaced by a newer request")
                    await send_event(event="superseded", folder=m["folder"])
                except Exception as e:                  # the current face (if any) keeps working
                    await send_event(event="error", error=f"{type(e).__name__}: {e}")

        async def prime(m):
            async with work:
                if ls.avatar is not None:
                    pcm = np.frombuffer(base64.b64decode(m["pcm"]), dtype=np.int16)
                    audio = resample_to_16k(pcm, int(m.get("sample_rate", 24000)))
                    await loop.run_in_executor(None, ls.prime, audio)

        # The message loop only dispatches: anything long runs as its own task, so the loop keeps reading
        # (a loop stuck in a 90 s preparation once filled the queue and the connection timed out).
        async for raw in ws:
            m = json.loads(raw)
            cmd = m.get("cmd")
            if cmd == "load":
                loads["gen"] += 1
                asyncio.ensure_future(load(m, loads["gen"]))
            elif cmd == "speak":
                ls.latest_turn = max(ls.latest_turn, int(m["turn"]))
                asyncio.ensure_future(speak(m))
            elif cmd == "prime":                         # analyse a thinking sound ahead of time
                asyncio.ensure_future(prime(m))
            elif cmd == "cancel":
                ls.cancelled.add(m["turn"])
            elif cmd == "look":
                async def set_look(look=m.get("look")):
                    async with work:
                        if ls.avatar is not None:
                            await loop.run_in_executor(None, ls.set_look, look)
                        else:
                            ls.look = ML.clean(look)
                asyncio.ensure_future(set_look())
            elif cmd == "preview":
                async def preview(m=m):
                    async with work:
                        try:
                            if ls.avatar is None:
                                raise RuntimeError("no idle video loaded")
                            pcm = np.frombuffer(base64.b64decode(m["pcm"]), dtype=np.int16)
                            audio = resample_to_16k(pcm, int(m.get("sample_rate", 24000)))
                            jpg = await loop.run_in_executor(None, ls.preview, m.get("look"), audio,
                                                             m.get("frame", 0), bool(m.get("show_area")))
                            await send_event(event="preview", id=m.get("id"), jpeg=base64.b64encode(jpg).decode(),
                                             frames=len(ls.avatar["frames"]))
                        except Exception as e:
                            await send_event(event="preview", id=m.get("id"), error=f"{type(e).__name__}: {e}")
                asyncio.ensure_future(preview())
            elif cmd == "frame":
                async def frame(m=m):
                    try:
                        if ls.avatar is None:
                            raise RuntimeError("no idle video loaded")
                        jpg, det = ls.frame_info(m.get("frame", 0))
                        await send_event(event="frame", id=m.get("id"), jpeg=base64.b64encode(jpg).decode(),
                                         det=det, w=ls.avatar["w"], h=ls.avatar["h"])
                    except Exception as e:
                        await send_event(event="frame", id=m.get("id"), error=f"{type(e).__name__}: {e}")
                asyncio.ensure_future(frame())
            elif cmd == "ping":
                await send_event(event="pong")

    # Local connection to our own app: no keepalive pings (the worker already exits with the app), so a busy
    # moment can never be mistaken for a dead connection.
    async with websockets.serve(handler, "127.0.0.1", port, max_size=None, ping_interval=None):
        log(f"lip-sync worker listening on 127.0.0.1:{port}")
        print(json.dumps({"event": "listening", "port": port}), flush=True)
        await asyncio.Future()


def exit_with_parent(pid):
    """Quit when the app process ends (even if it crashes), so no orphaned worker keeps holding the port and
    ~3 GB of GPU memory. Uses a Windows process handle (reading stdin in a thread freezes other stdin checks)."""
    import ctypes
    import threading

    def watch():
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
        if handle:
            k32.WaitForSingleObject(handle, 0xFFFFFFFF)           # INFINITE: returns when the app exits
        os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--decoder", choices=["fast", "full"], default="fast")
    ap.add_argument("--lip-fps", type=float, default=0, help="mouth frames per second (0 = the video's rate)")
    ap.add_argument("--parent-pid", type=int, default=0, help="quit when this process ends (set by the app)")
    ap.add_argument("--options", default="{}", help="advanced options as JSON (see OPTIONS)")
    a = ap.parse_args()
    if a.parent_pid and sys.platform == "win32":
        exit_with_parent(a.parent_pid)
    asyncio.run(serve(a.port, a.batch, a.decoder, a.lip_fps, json.loads(a.options)))
