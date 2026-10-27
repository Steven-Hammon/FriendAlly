"""Graphics memory of the lip-sync worker, per setting: decoder (fast / full) and batch size.

Loads MuseTalk in this process, prepares starter Poppy (her lips are cached), generates mouth frames for 4 s of
speech and reports PyTorch's peak memory and the card's total use. Nothing else should be using the card.

    .venv-video\\Scripts\\python tests\\lip_vram.py fast 8
"""
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar_studio"))


def card_mb():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout
    return int(out.split()[0])


def main(decoder, batch):
    import json
    import torch
    import lipsync_worker as W
    before = card_mb()
    ls = W.LipSync(batch_size=batch, decoder=decoder)
    folder = ROOT / "starter" / "poppy"
    look = json.loads((folder / "idle_videos" / "Idle.look.json").read_text())
    ls.load_avatar(folder, video=folder / "idle_videos" / "Idle.mp4", look=look)
    loaded = card_mb() - before
    torch.cuda.empty_cache()
    print(f"  after loading: card +{loaded} MB, after empty_cache +{card_mb() - before} MB, "
          f"reserved {torch.cuda.memory_reserved() / 2 ** 20:.0f} MB")
    torch.cuda.reset_peak_memory_stats()
    t = np.linspace(0, 4, 16000 * 4, dtype=np.float32)
    speech = (0.3 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 3 * t) > 0)).astype(np.float32)
    t0 = time.perf_counter()
    n = 0
    for item in ls.faces_for(speech, turn=1, start_frame=0):
        n += 1
    secs = time.perf_counter() - t0
    peak = torch.cuda.max_memory_allocated() / 2 ** 20
    reserved = torch.cuda.max_memory_reserved() / 2 ** 20
    print(f"decoder={decoder} batch={batch}: card +{card_mb() - before} MB, torch peak {peak:.0f} MB "
          f"(reserved {reserved:.0f} MB), {n} items in {secs:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "fast", int(sys.argv[2]) if len(sys.argv) > 2 else 8)
