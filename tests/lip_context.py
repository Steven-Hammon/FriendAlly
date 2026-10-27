"""Does every sentence get its mouth frames with each "Sound around each mouth frame" setting?

Runs the lip-sync worker's own generation (faces_for) on real spoken sentences of different lengths, for audio
context 1-4, and reports frames made vs. frames expected, errors, and time.

    .venv-video\\Scripts\\python tests\\lip_context.py <folder of 16 kHz .wav files> [decoder] [batch]
"""
import sys
import time
from pathlib import Path

import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar_studio"))


def main(folder, decoder="fast", batch=8):
    import json
    import lipsync_worker as W
    wavs = sorted(Path(folder).glob("*.wav"))
    ls = W.LipSync(batch_size=batch, decoder=decoder)
    poppy = ROOT / "starter" / "poppy"
    look = json.loads((poppy / "idle_videos" / "Idle.look.json").read_text())
    ls.load_avatar(poppy, video=poppy / "idle_videos" / "Idle.mp4", look=look)
    for ctx in (1, 2, 3, 4):
        ls.opt["audio_context"] = ctx
        ls.feature_cache.clear()
        for w in wavs:
            pcm, sr = sf.read(w, dtype="float32")
            want = int(len(pcm) / sr * ls.rate())
            t0 = time.perf_counter()
            try:
                import numpy as np
                faces = [f for _, _, f in ls.faces_for(pcm, turn=1, start_frame=0)]
                got, err = len(faces), ""
                # mouth movement: how much the lower-middle of the face changes from frame to frame
                m = np.stack([f[150:230, 80:176].astype(np.float32) for f in faces])
                move = float(np.abs(np.diff(m, axis=0)).mean())
                err = f"mouth movement {move:.2f}"
            except BaseException as e:                     # MuseTalk calls exit() on a bad audio window
                got, err = -1, f"{type(e).__name__}: {e}"
            print(f"context {ctx}  {w.name} {len(pcm) / sr:5.2f}s: frames {got}/{want} "
                  f"in {time.perf_counter() - t0:.2f}s {err}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "fast", int(sys.argv[3]) if len(sys.argv) > 3 else 8)
