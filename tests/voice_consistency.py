"""How steady is the Qwen3-TTS VoiceDesign voice from sentence to sentence?

Speaks the same lines (with changing emotions, like a real conversation) for each voice set-up and measures the
median pitch of every line. A steady voice = small spread; a "cute girl" sits well above an adult woman's voice.
Saves the audio so you can listen: runtime_test/voice/<setup>/<n>.wav

    .venv\\Scripts\\python tests\\voice_consistency.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "runtime_test" / "voice"

LINES = [("Hey there! It's super nice to meet you.", "happy"),
         ("Oh no, that sounds really stressful.", "worried"),
         ("Hmm, I'm not sure about that one.", "confused"),
         ("That's so not fair, I wanted the last strawberry!", "pouting"),
         ("Okay, take care of yourself out there.", "sad"),
         ("Ha! You really did that? That's amazing!", "laughing"),
         ("Stop it, that's really mean.", "angry"),
         ("The stars are so pretty tonight.", "love")]

GIRL = "A cute 14-year-old girl"
CONCRETE = ("A cute 14-year-old girl with a high, light, sweet voice and a soft American accent. Youthful, gentle "
            "and bright; small and clear, never deep or husky.")

SETUPS = {
    # name: (description, emotion style, temperature, fixed seed)
    "now": ("A warm, friendly young woman in her twenties with a soft, clear American accent.", "current", 0.9, False),
    "girl": (GIRL, "current", 0.9, False),
    "concrete": (CONCRETE, "current", 0.9, False),
    "concrete_steady": (CONCRETE, "delivery", 0.6, True),
}


def delivery(emotion):
    """Emotion as delivery only (never a different kind of voice)."""
    return f"Same voice in every line; only the delivery changes: say this in a {emotion} way."


def pitch(audio, sr):
    import librosa
    f0, voiced, _ = librosa.pyin(audio, fmin=80, fmax=600, sr=sr, frame_length=1024)
    f0 = f0[voiced & ~np.isnan(f0)]
    return float(np.median(f0)) if len(f0) else float("nan")


def main():
    import torch
    from adapters.tts_qwen import QwenTTS, direction_for
    tts = QwenTTS("A voice.")
    results = {}
    for name, (desc, style, temp, seed) in SETUPS.items():
        (OUT / name).mkdir(parents=True, exist_ok=True)
        pitches = []
        for n, (text, emo) in enumerate(LINES):
            instruct = f"{desc} {direction_for(emo) if style == 'current' else delivery(emo)}"
            if seed:
                torch.manual_seed(1234)
            parts = [a for a, sr, _ in tts.model.generate_voice_design_streaming(
                text=text, instruct=instruct, language="English", temperature=temp, chunk_size=8)]
            audio = np.concatenate(parts).astype(np.float32)
            sf.write(OUT / name / f"{n + 1}_{emo}.wav", audio, 24000)
            pitches.append(pitch(audio, 24000))
        p = np.array(pitches)
        results[name] = {"median_hz": [round(x) for x in p], "spread_hz": round(float(np.nanstd(p)), 1),
                         "lowest_hz": round(float(np.nanmin(p))), "mean_hz": round(float(np.nanmean(p)))}
        print(name, results[name], flush=True)
    (OUT / "results.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
