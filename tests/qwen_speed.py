"""Speed check for faster-qwen3-tts VoiceDesign streaming on this GPU.
Run: .venv-tts\\Scripts\\python tests\\qwen_speed.py   (or .venv once installed there)"""
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from huggingface_hub import snapshot_download
from faster_qwen3_tts import FasterQwen3TTS

OUT = Path(__file__).resolve().parent.parent / "tts_bakeoff"
VOICE = "A warm, friendly young woman in her twenties with a soft, clear American accent."
LINES = [
    ("Speak in a very sad, with a heavy, tearful voice and slower pace tone.",
     "Oh no... I'm so sorry about your grandmother. I really hope she's okay."),
    ("Speak in an extremely excited and bubbly, energetic and fast tone.",
     "You passed? That's amazing, I knew you could do it!"),
    ("Speak naturally and warmly, like a close friend.", "Hmm, let me think about that for a second."),
]

t = time.perf_counter()
model = FasterQwen3TTS.from_pretrained(snapshot_download("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
                                                         local_files_only=True), device="cuda")
print(f"load {time.perf_counter() - t:.1f}s, VRAM {torch.cuda.memory_allocated() / 2**30:.1f} GB")
t = time.perf_counter()
for _ in model.generate_voice_design_streaming(text="Warm up.", instruct=VOICE, language="English"):
    pass
print(f"warm-up {time.perf_counter() - t:.1f}s")

for chunk_size in (8, 12):
    for i, (emo, text) in enumerate(LINES):
        t0 = time.perf_counter()
        first, chunks = None, []
        for audio, sr, timing in model.generate_voice_design_streaming(
                text=text, instruct=f"{VOICE} {emo}", language="English", chunk_size=chunk_size):
            first = first or time.perf_counter() - t0
            chunks.append(audio)
        total = time.perf_counter() - t0
        a = np.concatenate(chunks)
        sf.write(OUT / f"fast_{chunk_size}_{i}.wav", a, sr)
        print(f"chunk {chunk_size:2}: first audio {first * 1000:5.0f} ms, {len(a) / sr:4.1f}s audio in {total:4.1f}s "
              f"(RTF {total / (len(a) / sr):.2f}) | {text[:40]}")
