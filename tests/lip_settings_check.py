"""How do a set of lip-sync settings hold up on this computer? Graphics memory, mouth frames per second (the GPU
part), the per-frame processor part (grading, sharpening, enlarging, JPEG) and the size of each frame sent to the
window, compared with the defaults. Uses starter Poppy and a spoken sentence.

    .venv-video\\Scripts\\python tests\\lip_settings_check.py <16 kHz wav>
"""
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar_studio"))

SETUPS = {
    "defaults (fast, batch 8, smooth 20/20, cubic, JPEG 85)": {
        "batch": 8, "options": {"upscale": "cubic", "jpeg_quality": 85, "smooth_position": 20, "smooth_size": 20},
        "look": {}},
    "user's 3060 settings (fast, batch 16, smooth 20/20, lanczos, JPEG 100)": {
        "batch": 16, "options": {"upscale": "lanczos", "jpeg_quality": 100, "smooth_position": 20, "smooth_size": 20},
        "look": {"zone": {"left": 0.28, "right": 0.92, "top": 0.63, "bottom": 0.85}, "mouth_size": 0.4,
                 "brightness": 0, "sharpen": 2.0, "size_x": 0.60, "size_y": 0.14}},
}


def card_mb():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout
    return int(out.split()[0])


def main(wav):
    import lipsync_worker as W
    pcm, sr = sf.read(wav, dtype="float32")
    poppy = ROOT / "starter" / "poppy"
    base_look = json.loads((poppy / "idle_videos" / "Idle.look.json").read_text())
    for name, s in SETUPS.items():
        before = card_mb()
        ls = W.LipSync(batch_size=s["batch"], decoder="fast", options=s["options"])
        look = {**base_look, **s["look"]}
        t0 = time.perf_counter()
        ls.load_avatar(poppy, video=poppy / "idle_videos" / "Idle.mp4", look=look)
        prep = time.perf_counter() - t0
        idle_mb = card_mb() - before
        t1 = time.perf_counter()
        faces = [(k, f) for _, k, f in ls.faces_for(pcm, turn=1, start_frame=0)]
        gen = time.perf_counter() - t1
        peak_mb = card_mb() - before
        t2 = time.perf_counter()
        jpgs = [ls.compose(k, f) for k, f in faces]
        comp = time.perf_counter() - t2
        sizes = [len(j[0] if isinstance(j, tuple) else j) for j in jpgs]
        print(f"\n{name}\n  preparing the face: {prep:.1f}s | graphics memory: {idle_mb} MB loaded, {peak_mb} MB talking\n"
              f"  GPU: {len(faces) / gen:.0f} mouth frames/s (needs {ls.rate():.0f}) | processor: {comp / len(faces) * 1000:.1f} ms"
              f" per frame ({len(faces) / comp:.0f} frames/s) | frame size {np.mean(sizes) / 1024:.0f} KB"
              f" ({np.mean(sizes) * ls.rate() * 8 / 1e6:.1f} Mbit/s to the window)", flush=True)
        del ls
        import gc
        import torch
        gc.collect()
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main(sys.argv[1])
