"""Can the voices say what the brain writes? Each sentence (symbols as a model might write them) is spoken raw and
after clean_for_speech, by Kokoro and by the cloned Qwen3-TTS voice of a friend; Whisper writes down what was
actually said, to compare with what should have been.

    .venv\\Scripts\\python tests\\tts_symbols.py <friend id>
Report: runtime_test/tts_symbols.md (and the audio in runtime_test/tts_symbols/)
"""
import gc
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core.orchestrator import clean_for_speech  # noqa: E402

SENTENCES = [
    ("Have you seen *The Network*? It's great!", "have you seen the network its great"),
    ("About 80% of the ocean is unexplored.", "about eighty percent of the ocean is unexplored"),
    ("A coffee costs about $5.50 these days.", "a coffee costs about five dollars fifty these days"),
    ("I usually wake up at 7:30 am.", "i usually wake up at seven thirty am"),
    ("It's 25°C here today.", "its twenty five degrees celsius here today"),
    ("Wait—really? That's wild…", "wait really thats wild"),
    ("Mix 2 cups of flour & 2 eggs.", "mix two cups of flour and two eggs"),
    ("15% of 80 is 12.", "fifteen percent of eighty is twelve"),
    ("My email is poppy@friendally.com.", "my email is poppy at friendally dot com"),
    ("I'd rate it 10/10!", "id rate it ten out of ten"),
    ("My #1 song is Imagine.", "my number one song is imagine"),
    ("Breaking Bad ran from 2008–2013.", "breaking bad ran from two thousand eight to two thousand thirteen"),
    ("He said “I'll be back.”", "he said ill be back"),
    ("I'm so happy 😊!", "im so happy"),
    ("(laughs) That's funny.", "thats funny"),
    ("The moon is about 384,400 km away.", "the moon is about three hundred eighty four thousand four hundred kilometers away"),
]


def voices(friend):
    from app import make_tts
    cfg = yaml.safe_load((ROOT / "config.default.yaml").read_text(encoding="utf-8"))
    over = yaml.safe_load((ROOT / "characters" / friend / "character.yaml").read_text(encoding="utf-8")) or {}
    tts = {**cfg["tts"], **(over.get("tts") or {})}
    ref = ROOT / "characters" / friend / "voice"
    text = json.loads((ref / "reference.json").read_text(encoding="utf-8"))["text"]
    yield "kokoro", lambda: make_tts({**tts, "backend": "kokoro"})
    yield "qwen3-clone", lambda: make_tts({**tts, "backend": "qwen3-clone"}, (str(ref / "reference.wav"), text))


def main(friend):
    from faster_whisper import WhisperModel
    asr = WhisperModel("small.en", device="cuda", compute_type="float16")
    out_dir = ROOT / "runtime_test" / "tts_symbols"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = ["# Can the voices say what the brain writes?\n",
          "Whisper's transcript of each sentence spoken raw and after the clean-up.\n"]
    for name, make in voices(friend):
        import torch
        tts = make()
        md.append(f"\n## {name}\n\n| Written | Raw: heard | Cleaned text | Cleaned: heard |\n|---|---|---|---|")
        for i, (sentence, _) in enumerate(SENTENCES):
            heard = []
            for variant, text in (("raw", sentence), ("clean", clean_for_speech(sentence))):
                audio = np.concatenate(list(tts.stream(text, "neutral", should_stop=lambda: False)) or [np.zeros(1)])
                path = out_dir / f"{name}_{i:02d}_{variant}.wav"
                sf.write(path, audio, 24000)
                segs, _ = asr.transcribe(str(path), language="en", beam_size=5)
                heard.append(" ".join(s.text.strip() for s in segs))
            md.append(f"| {sentence} | {heard[0]} | {clean_for_speech(sentence)} | {heard[1]} |")
            print(f"{name:12} {sentence[:40]:40} raw: {heard[0][:60]:60} clean: {heard[1][:60]}", flush=True)
        del tts
        gc.collect()
        torch.cuda.empty_cache()
    (ROOT / "runtime_test" / "tts_symbols.md").write_text("\n".join(md), encoding="utf-8")
    print("saved runtime_test/tts_symbols.md")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "poppy")
