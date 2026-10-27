"""Is MuseTalk's mouth systematically early/late vs the audio? Correlate mouth-openness with loudness.
    .venv-video\\Scripts\\python tests\\lipsync_offset.py runtime_test\\lip\\mog speech.wav
"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar_studio"))
import lipsync_worker as W  # noqa: E402

FOLDER, WAV = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()   # resolve before the worker chdirs
ls = W.LipSync(batch_size=8)
ls.load_avatar(FOLDER)
import cv2  # noqa: E402

audio, sr = sf.read(str(WAV), dtype="float32")
if sr != 16000:
    audio = np.interp(np.linspace(0, len(audio) - 1, int(len(audio) * 16000 / sr)), np.arange(len(audio)), audio)
audio = audio.astype(np.float32)
fps = ls.avatar["fps"]
open_amt = []
for i, k, jpg in ls.frames_for(audio, turn=1, start_frame=0):
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_GRAYSCALE)
    x1, y1, x2, y2 = ls.avatar["coords"][k]
    h = y2 - y1
    mouth = img[y1 + int(h * .62):y1 + int(h * .90), x1 + int((x2 - x1) * .30):x1 + int((x2 - x1) * .70)]
    idle = cv2.cvtColor(ls.avatar["frames"][k], cv2.COLOR_BGR2GRAY)[y1 + int(h * .62):y1 + int(h * .90), x1 + int((x2 - x1) * .30):x1 + int((x2 - x1) * .70)]
    open_amt.append(float(np.abs(mouth.astype(float) - idle.astype(float)).mean()))   # change vs closed-mouth idle
open_amt = np.array(open_amt)
hop = int(16000 / fps)
loud = np.array([np.sqrt(np.mean(audio[i * hop:(i + 1) * hop] ** 2)) for i in range(len(open_amt))])
a = (open_amt - open_amt.mean()) / (open_amt.std() + 1e-9)
b = (loud - loud.mean()) / (loud.std() + 1e-9)
lags = range(-8, 9)
corr = [float(np.mean(a[max(0, l):len(a) + min(0, l)] * b[max(0, -l):len(b) - max(0, l)])) for l in lags]
best = list(lags)[int(np.argmax(corr))]
print("correlation by lag (frames; + = mouth later than sound):")
print("  " + "  ".join(f"{l:+d}:{c:.2f}" for l, c in zip(lags, corr)))
print(f"best lag {best:+d} frames = {best * 1000 / fps:+.0f} ms   (peak corr {max(corr):.2f})")
