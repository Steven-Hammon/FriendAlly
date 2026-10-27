"""Speech-to-text bake-off on runtime_test/stt (made by tests/stt_testset.py).

    .venv-stt-test\\Scripts\\python tests\\stt_bakeoff.py qwen|phonon|whistle
Prints word error rate (real read speech / conversational lines), time per clip (warm), and memory; writes
runtime_test/stt/results_<engine>.json with every transcript.
"""
import base64
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "runtime_test" / "stt"
os.environ["NEEDLE_TELEMETRY"] = "0"          # Whistle's anonymous usage counts: off


def gpu_used_mb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True).stdout
        return int(out.split()[0])
    except Exception:
        return None


def ram_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1e6
    except Exception:
        return None


def normalise(t):
    t = t.lower().replace("’", "'")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return " ".join(w.strip("'") for w in t.split())


# ---- engines: each returns a function (path, audio) -> text --------------------------------------------
def qwen():
    import httpx
    client = httpx.Client(timeout=120)

    def run(path, audio):
        buf = io.BytesIO()
        sf.write(buf, audio, 16000, format="WAV", subtype="PCM_16")
        payload = {"model": "frozenlab/qwen3-asr:0.6b", "stream": False, "keep_alive": -1,
                   "options": {"num_ctx": 2048},
                   "messages": [{"role": "user", "content": "", "images": [base64.b64encode(buf.getvalue()).decode()]}]}
        text = client.post("http://localhost:11434/api/chat", json=payload).json()["message"]["content"]
        if "<asr_text>" in text:
            text = text.split("<asr_text>", 1)[1]
        return re.sub(r"</?asr_text>", "", text).strip()
    return run


def phonon():
    import fermion                                  # Phonon-2 (Fermion Research), CPU engine on Windows
    speech = fermion.load_speech(os.environ.get("PHONON_PATH", "phonon-2"))   # a local folder if the hub is slow
    hotwords = os.environ.get("HOTWORDS", "").split(",") if os.environ.get("HOTWORDS") else []

    def run(path, audio):
        out = speech.transcribe_array(audio, hotwords=hotwords) if hotwords else speech.transcribe_array(audio)
        return out[0] if isinstance(out, tuple) else (out["text"] if isinstance(out, dict) else str(out))
    return run


def whistle():
    import needle                                   # Whistle (Cactus Compute)

    def run(path, audio):
        out = needle.transcribe(str(path))
        return out["text"] if isinstance(out, dict) else str(out)
    return run


def main(engine):
    import jiwer
    items = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    g0, r0 = gpu_used_mb(), ram_mb()
    t = time.perf_counter()
    run = {"qwen": qwen, "phonon": phonon, "whistle": whistle}[engine]()
    first = items[0]
    audio, _ = sf.read(DATA / first["file"], dtype="float32")
    run(DATA / first["file"], audio)                # warm up (model load, first-run costs)
    load_s = time.perf_counter() - t
    g1, r1 = gpu_used_mb(), ram_mb()
    rows = []
    for it in items:
        audio, _ = sf.read(DATA / it["file"], dtype="float32")
        t = time.perf_counter()
        hyp = run(DATA / it["file"], audio)
        ms = (time.perf_counter() - t) * 1000
        rows.append({**it, "hyp": hyp, "ms": round(ms), "secs": round(len(audio) / 16000, 2)})
    out = {"engine": engine, "load_s": round(load_s, 1), "gpu_mb_added": (g1 - g0) if g0 is not None else None,
           "ram_mb_added": round(r1 - r0) if r0 is not None else None, "rows": rows}
    for kind in ("real", "chat"):
        sel = [r for r in rows if r["kind"] == kind]
        wer = jiwer.wer([normalise(r["text"]) for r in sel], [normalise(r["hyp"]) or "-" for r in sel])
        ms = np.array([r["ms"] for r in sel])
        secs = np.array([r["secs"] for r in sel])
        out[kind] = {"wer": round(wer * 100, 1), "median_ms": int(np.median(ms)), "max_ms": int(ms.max()),
                     "ms_per_audio_s": round(float((ms / secs).mean()), 1)}
    (DATA / f"results_{engine}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"{engine}: load+warm {out['load_s']} s, GPU +{out['gpu_mb_added']} MB, RAM +{out['ram_mb_added']} MB")
    for kind in ("real", "chat"):
        k = out[kind]
        print(f"  {kind:4}: WER {k['wer']:5.1f}%   median {k['median_ms']} ms per clip (max {k['max_ms']}),"
              f" {k['ms_per_audio_s']} ms per second of audio")


if __name__ == "__main__":
    main(sys.argv[1])
