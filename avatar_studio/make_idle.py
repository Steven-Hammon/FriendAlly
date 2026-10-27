"""Make a looping idle video from one photo (V2 avatar, layer 1). Separate module, own venv (.venv-video).

    .venv-video\\Scripts\\python avatar_studio\\make_idle.py --photo face.jpg --out idle.mp4 [--seed 123]

Model: LTX-Video 2B 0.9.8 distilled (diffusers LTXConditionPipeline). The photo is the first AND last
keyframe, so the clip starts and ends on the same pose; the last few frames are blended into frame 0 for a
seamless loop. The T5 prompt encoding is cached per prompt, so a "Redo" only runs the video model.
Progress is printed as JSON lines ({"stage": ..., "pct": ...}) for the main app to show.
"""
import argparse
import gc
import hashlib
import json
import os
import random
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "idle_prompts"
CKPT_REPO, CKPT_FILE = "Lightricks/LTX-Video", "ltxv-2b-0.9.8-distilled.safetensors"
CFG_REPO = "Lightricks/LTX-Video-0.9.5"
T5_REPO = "mcmonkey/google_t5-v1_1-xxl_encoderonly"
DEFAULT_PROMPT = ("A person standing idle and relaxed, breathing gently, swaying very slightly, blinking "
                  "naturally, mouth closed, calm neutral expression, static camera, same lighting and background.")
DEFAULT_NEGATIVE = ("talking, open mouth, moving lips, distorted face, morphing, blurry, low quality, "
                    "flickering, camera movement, zoom, extra limbs")
DISTILLED_TIMESTEPS = [1000, 993, 987, 981, 975, 909, 725, 0.03]


def say(stage, pct=None, **extra):
    print(json.dumps({"stage": stage, "pct": pct, **extra}), flush=True)


def encode_prompt(prompt, torch, dtype):
    """T5-XXL is 9.5 GB: encode once, cache to disk, free it."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / (hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:16] + ".pt")
    if f.exists():
        say("prompt (cached)", 10)
        d = torch.load(f)
        return d["embeds"], d["mask"]
    from transformers import T5EncoderModel, T5Tokenizer
    say("loading text encoder", 3)
    tok = T5Tokenizer.from_pretrained(CFG_REPO, subfolder="tokenizer")
    enc = T5EncoderModel.from_pretrained(T5_REPO, torch_dtype=dtype)
    device = "cuda"
    try:
        enc.to(device)
    except torch.cuda.OutOfMemoryError:
        device = "cpu"                                  # slower, but it's one short prompt
        enc.to(device)
    say(f"encoding prompt on {device}", 8)
    ids = tok(prompt, padding="max_length", max_length=256, truncation=True, return_tensors="pt")
    with torch.no_grad():
        embeds = enc(ids.input_ids.to(device), attention_mask=ids.attention_mask.to(device))[0]
    embeds, mask = embeds.to("cpu", dtype), ids.attention_mask.to("cpu")
    torch.save({"embeds": embeds, "mask": mask}, f)
    del enc
    gc.collect()
    torch.cuda.empty_cache()
    return embeds, mask


def seamless(frames, blend=4):
    """Drop the final frame (≈ frame 0) and blend the last few into frame 0 so the loop has no pop."""
    import numpy as np
    from PIL import Image
    frames = frames[:-1]
    first = np.asarray(frames[0], dtype=np.float32)
    for k in range(1, blend + 1):
        i = len(frames) - k
        a = k / (blend + 1)                             # closer to the end -> more like frame 0
        mixed = np.asarray(frames[i], dtype=np.float32) * (1 - a) + first * a
        frames[i] = Image.fromarray(mixed.clip(0, 255).astype("uint8"))
    return frames


DEFAULTS = {"prompt": DEFAULT_PROMPT, "negative": DEFAULT_NEGATIVE, "width": 480, "height": 832, "seconds": 5.0,
            "fps": 24, "steps": 20, "cfg": 3.0}
# Benchmarked on an RTX 3060 (same photo/seed): 480x832x5s at 8 steps/cfg 1 = 33 s but stiff; 20 steps = 54 s with
# blinks; 20 steps + cfg 3 + negative = ~100 s, the most natural motion (peak VRAM 7.4 GB with CPU offload).


def main():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")     # models come from download_idle_video_models.bat
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prompt", default=DEFAULTS["prompt"])
    ap.add_argument("--negative", default=DEFAULTS["negative"])   # only used when cfg > 1
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--width", type=int, default=DEFAULTS["width"])      # rounded to multiples of 32
    ap.add_argument("--height", type=int, default=DEFAULTS["height"])
    ap.add_argument("--seconds", type=float, default=DEFAULTS["seconds"])
    ap.add_argument("--fps", type=int, default=DEFAULTS["fps"])
    ap.add_argument("--steps", type=int, default=DEFAULTS["steps"])     # 8 = the distilled model's own schedule
    ap.add_argument("--cfg", type=float, default=DEFAULTS["cfg"])       # 1 = off (what the distilled model expects)
    a = ap.parse_args()
    W, H = max(32, a.width // 32 * 32), max(32, a.height // 32 * 32)
    N = max(9, int(round(a.seconds * a.fps)) // 8 * 8 + 1)             # LTX needs 8k+1 frames
    seed = a.seed if a.seed is not None else random.randint(1, 2**31 - 1)
    t0 = time.perf_counter()

    import torch
    from PIL import Image, ImageOps
    from huggingface_hub import hf_hub_download
    from diffusers import AutoencoderKLLTXVideo, FlowMatchEulerDiscreteScheduler, LTXConditionPipeline, \
        LTXVideoTransformer3DModel
    from diffusers.pipelines.ltx.pipeline_ltx_condition import LTXVideoCondition
    from diffusers.utils import export_to_video
    dt = torch.bfloat16
    use_cfg = a.cfg > 1.0

    # Stage 1: text encoder (9.5 GB) -> embeddings -> freed before the video model loads.
    embeds, mask = encode_prompt(a.prompt, torch, dt)
    neg = encode_prompt(a.negative, torch, dt) if use_cfg else None

    # Stage 2: video model. CPU offload moves each part to the GPU only while it works, so the
    # transformer is off the GPU before the (tiled) VAE decode -> lower peak VRAM.
    say("loading video model", 15)
    ckpt = hf_hub_download(CKPT_REPO, CKPT_FILE)
    transformer = LTXVideoTransformer3DModel.from_single_file(ckpt, config=CFG_REPO, subfolder="transformer",
                                                              torch_dtype=dt)
    vae = AutoencoderKLLTXVideo.from_single_file(ckpt, config=CFG_REPO, subfolder="vae", torch_dtype=dt)
    scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(CFG_REPO, subfolder="scheduler")
    pipe = LTXConditionPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None,
                                transformer=transformer)
    pipe.enable_model_cpu_offload()
    pipe.vae.enable_tiling()
    torch.cuda.reset_peak_memory_stats()

    photo = ImageOps.fit(Image.open(a.photo).convert("RGB"), (W, H), Image.LANCZOS)
    conds = [LTXVideoCondition(image=photo, frame_index=0, strength=1.0),
             LTXVideoCondition(image=photo, frame_index=N - 1, strength=1.0)]     # first = last = photo
    distilled = a.steps == len(DISTILLED_TIMESTEPS)
    steps = len(DISTILLED_TIMESTEPS) if distilled else a.steps
    t_gen = time.perf_counter()

    def on_step(p, i, t, kw):
        say("generating", 20 + int(70 * (i + 1) / steps), step=f"{i + 1}/{steps}")
        return kw

    say("generating", 20, seed=seed, size=f"{W}x{H}", frames=N, steps=steps, cfg=a.cfg)
    kw = dict(conditions=conds, prompt_embeds=embeds.to("cuda"), prompt_attention_mask=mask.to("cuda"),
              width=W, height=H, num_frames=N, frame_rate=a.fps, guidance_scale=a.cfg,
              image_cond_noise_scale=0.0, decode_timestep=0.05, decode_noise_scale=0.025,
              generator=torch.Generator("cuda").manual_seed(seed), output_type="pil", callback_on_step_end=on_step)
    kw.update(timesteps=DISTILLED_TIMESTEPS) if distilled else kw.update(num_inference_steps=steps)
    if use_cfg:
        kw.update(negative_prompt_embeds=neg[0].to("cuda"), negative_prompt_attention_mask=neg[1].to("cuda"))
    frames = pipe(**kw).frames[0]
    gen_s = time.perf_counter() - t_gen
    say("saving", 95)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    export_to_video(seamless(frames), a.out, fps=a.fps)
    say("done", 100, seed=seed, seconds=round(time.perf_counter() - t0, 1), generate_seconds=round(gen_s, 1),
        peak_vram_gb=round(torch.cuda.max_memory_allocated() / 2**30, 1), size=f"{W}x{H}", frames=N, out=a.out)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                                # report cleanly to the app
        msg = f"{type(e).__name__}: {e}"
        if "cached files" in msg or "LocalEntryNotFound" in msg or "offline mode" in msg:
            msg = "the video model isn't downloaded yet: run download_idle_video_models.bat (about 16 GB), then try again"
        elif "OutOfMemory" in msg:
            msg = "the GPU ran out of memory: close other GPU programs, or lower the size/length in the video settings"
        say("error", None, error=msg)
        sys.exit(1)
