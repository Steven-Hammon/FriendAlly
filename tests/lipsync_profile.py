"""Where does lip-sync time go? Run with the video venv:
    .venv-video\\Scripts\\python tests\\lipsync_profile.py runtime_test\\lip\\mog
"""
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar_studio"))
folder = Path(sys.argv[1]).resolve()
import lipsync_worker as W  # noqa: E402

ls = W.LipSync(batch_size=int(sys.argv[2]) if len(sys.argv) > 2 else 8, decoder=sys.argv[3] if len(sys.argv) > 3 else 'fast')
ls.load_avatar(folder)
import cv2  # noqa: E402
import soundfile as sf  # noqa: E402
torch = ls.torch
sr = 16000
audio = (np.sin(np.linspace(0, 400 * np.pi * 4, sr * 4)) * 0.3).astype(np.float32)   # 4 s of tone
av = ls.avatar
for rep in range(2):
    T = {"whisper": 0, "unet": 0, "vae": 0, "blend": 0, "jpeg": 0}
    t = time.perf_counter()
    feats = ls.audio.feature_extractor(audio, return_tensors="pt", sampling_rate=16000).input_features
    chunks = ls.audio.get_whisper_chunk([feats.to(ls.dtype)], ls.device, ls.dtype, ls.whisper, len(audio),
                                        fps=av["fps"], audio_padding_length_left=2, audio_padding_length_right=2)
    torch.cuda.synchronize(); T["whisper"] += time.perf_counter() - t
    n = len(chunks)
    from musetalk.utils.blending import get_image_blending
    for b in range(0, n, ls.batch_size):
        idx = [j % len(av["frames"]) for j in range(b, min(n, b + ls.batch_size))]
        t = time.perf_counter()
        with torch.no_grad():
            ab = ls.pe(chunks[b:b + len(idx)].to(ls.device))
            lb = torch.cat([av["latents"][k] for k in idx], 0).to(ls.device, ls.dtype)
            pred = ls.unet.model(lb, ls.timesteps, encoder_hidden_states=ab).sample
            torch.cuda.synchronize(); T["unet"] += time.perf_counter() - t; t = time.perf_counter()
            faces = ls._decode(pred)
        T["vae"] += time.perf_counter() - t
        for k, face in zip(idx, faces):
            t = time.perf_counter()
            x1, y1, x2, y2 = av["coords"][k]
            face = cv2.resize(face.astype(np.uint8), (x2 - x1, y2 - y1))
            out = get_image_blending(av["frames"][k], face, [x1, y1, x2, y2], av["masks"][k], av["boxes"][k])
            T["blend"] += time.perf_counter() - t; t = time.perf_counter()
            cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])
            T["jpeg"] += time.perf_counter() - t
    total = sum(T.values())
    print(f"run {rep + 1} batch {ls.batch_size}: {n} frames, {n / total:.1f} fps  | " +
          "  ".join(f"{k} {v * 1000 / n:.1f} ms/frame" for k, v in T.items()))
