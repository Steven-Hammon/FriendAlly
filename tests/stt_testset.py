"""Builds runtime_test/stt/: 16 kHz WAVs + manifest.json [{file, text, kind}] for the speech-to-text bake-off.
  real: LibriSpeech read speech (hf-internal-testing/librispeech_asr_dummy, public test data)
  chat: conversational lines like the ones people say to their friend, spoken by Kokoro voices with light noise
"""
import io
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "runtime_test" / "stt"
CHAT = [
    "Hey Poppy, how are you doing today?",
    "I just got home from work and I'm absolutely exhausted.",
    "My sister Emma is coming to visit next weekend.",
    "Do you remember what I told you about my new job?",
    "I'm thinking about getting a little puppy, maybe a beagle.",
    "Boo! Did I scare you? Are you really scared right now?",
    "Can you believe it's already October? The year went so fast.",
    "I had pasta for dinner and watched a funny movie.",
    "Well, I'm gonna have to leave you for a little while, see you soon.",
    "What's your favourite thing about living in the forest?",
    "Honestly I'm a bit upset about what my boss said in the meeting.",
    "That's really sweet of you to say, thank you.",
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    items = []
    from huggingface_hub import HfApi, hf_hub_download
    import pyarrow.parquet as pq
    files = [f for f in HfApi().list_repo_files("hf-internal-testing/librispeech_asr_dummy", repo_type="dataset")
             if f.endswith(".parquet")]
    table = pq.read_table(hf_hub_download("hf-internal-testing/librispeech_asr_dummy", files[0], repo_type="dataset"))
    rows = table.to_pylist()
    for i, r in enumerate(rows[:24]):
        audio, sr = sf.read(io.BytesIO(r["audio"]["bytes"]), dtype="float32")
        if sr != 16000:
            raise SystemExit(f"unexpected sample rate {sr}")
        name = f"real_{i:02d}.wav"
        sf.write(OUT / name, audio, 16000)
        items.append({"file": name, "text": r["text"], "kind": "real"})
    sys.path.insert(0, str(ROOT))
    from adapters.tts import KokoroTTS
    import torch
    import torchaudio.functional as AF
    rng = np.random.default_rng(0)
    voices = ["am_michael", "bf_emma", "am_adam", "af_bella"]
    tts = KokoroTTS(voices[0])
    for i, text in enumerate(CHAT):
        v = voices[i % len(voices)]
        a = tts.synth(text, voice=v)
        a16 = AF.resample(torch.from_numpy(a), 24000, 16000).numpy()
        a16 = a16 * 0.8 + rng.normal(0, 0.004, len(a16)).astype(np.float32)     # light room noise
        name = f"chat_{i:02d}.wav"
        sf.write(OUT / name, a16, 16000)
        items.append({"file": name, "text": text, "kind": "chat"})
    (OUT / "manifest.json").write_text(json.dumps(items, indent=1), encoding="utf-8")
    secs = sum(sf.info(OUT / it["file"]).duration for it in items)
    print(f"{len(items)} clips ({sum(i['kind'] == 'real' for i in items)} real, "
          f"{sum(i['kind'] == 'chat' for i in items)} chat), {secs:.0f} s of audio -> {OUT}")


if __name__ == "__main__":
    main()
