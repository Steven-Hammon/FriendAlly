"""TTS bake-off: render the same emotional lines + thinking sounds with Qwen3-TTS (and Kokoro for
comparison) into tts_bakeoff/, plus an index.html to listen side by side.

Run with the TTS test venv:  .venv-tts\\Scripts\\python tests\\tts_bakeoff.py [qwen] [kokoro]
"""
import html
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

OUT = Path(__file__).resolve().parent.parent / "tts_bakeoff"
OUT.mkdir(exist_ok=True)

# (emotion label as FriendAlly produces it, text)
LINES = [
    ("neutral", "Hi! I was just sitting here wondering what you were up to."),
    ("intensely excited", "You passed? That's amazing, I knew you could do it!"),
    ("strongly sad", "Oh no... I'm so sorry about your grandmother. I really hope she's okay."),
    ("moderately hurt", "Well, that wasn't very nice. I was only trying to help."),
    ("moderately curious", "Octopuses? Ooh, did you know they have three hearts?"),
    ("strongly affectionate", "Goodnight. I'm really glad you're here with me."),
    ("strongly angry", "No. I told you three times already, and you still didn't listen!"),
    ("slightly amused", "Ha, you really fell for that one, didn't you?"),
]
FILLERS = ["Hmm...", "Mmm...", "Umm, let me think...", "Hmm, okay...", "Uhh...", "Ooh..."]

# Emotion words FriendAlly uses -> how a voice actor would be directed.
DIRECTION = {
    "happy": "happy and warm, smiling while speaking", "amused": "amused, with a little laugh in the voice",
    "affectionate": "soft, tender and affectionate", "curious": "curious and intrigued, with rising interest",
    "excited": "excited and bubbly, energetic and fast", "hopeful": "hopeful and gentle",
    "proud": "proud and beaming", "embarrassed": "embarrassed and a bit flustered",
    "confused": "confused and uncertain", "worried": "worried and anxious",
    "afraid": "scared, with a shaky, nervous voice", "sad": "sad, with a heavy, tearful voice and slower pace",
    "lonely": "lonely and quiet, a little wistful", "hurt": "hurt and upset, voice a bit wounded",
    "jealous": "jealous and sulky", "betrayed": "betrayed and deeply hurt",
    "irritated": "irritated and annoyed", "angry": "angry and sharp, with forceful emphasis",
    "furious": "furious, shouting with rage", "resentful": "bitter and resentful",
    "hateful": "cold and hateful",
}
LEVEL = {"slightly": "a little ", "moderately": "", "strongly": "very ", "intensely": "extremely "}


def instruct_for(label):
    parts = label.split()
    if len(parts) == 1:
        return "Speak naturally and warmly, like a close friend." if parts[0] == "neutral" else \
            f"Speak in a {DIRECTION.get(parts[0], parts[0])} tone."
    level, emo = parts[0], " ".join(parts[1:])
    return f"Speak in a {LEVEL.get(level, '')}{DIRECTION.get(emo, emo)} tone."



def local(repo):
    """Local snapshot folder: passing a path stops transformers from calling the Hub."""
    from huggingface_hub import snapshot_download
    return snapshot_download(repo, local_files_only=True)


def run_qwen(results):
    import torch
    from qwen_tts import Qwen3TTSModel
    t = time.perf_counter()
    model = Qwen3TTSModel.from_pretrained(local("Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"), device_map="cuda:0",
                                          dtype=torch.bfloat16, attn_implementation="sdpa")
    print(f"qwen load {time.perf_counter() - t:.1f}s; speakers: {model.get_supported_speakers()}")
    speakers = [s for s in ("Serena", "Vivian", "Ryan") if s.lower() in
                {x.lower() for x in model.get_supported_speakers()}]
    model.generate_custom_voice(text="Warm up.", speaker=speakers[0], language="English")
    for spk in speakers:
        for i, (label, text) in enumerate(LINES):
            ins = instruct_for(label)
            t = time.perf_counter()
            wavs, sr = model.generate_custom_voice(text=text, speaker=spk, language="English", instruct=ins)
            gen = time.perf_counter() - t
            name = f"qwen_{spk}_{i}.wav"
            sf.write(OUT / name, wavs[0], sr)
            dur = len(wavs[0]) / sr
            print(f"  {spk:7} {label:22} {dur:4.1f}s audio in {gen:4.1f}s  | {ins}")
            results.append({"engine": f"Qwen3-TTS {spk}", "row": i, "label": label, "text": text,
                            "instruct": ins, "file": name, "gen_s": round(gen, 2), "dur_s": round(dur, 2)})
        for j, f in enumerate(FILLERS):
            t = time.perf_counter()
            wavs, sr = model.generate_custom_voice(text=f, speaker=spk, language="English",
                                                   instruct="Thinking out loud, hesitating softly.")
            name = f"qwen_{spk}_filler{j}.wav"
            sf.write(OUT / name, wavs[0], sr)
            results.append({"engine": f"Qwen3-TTS {spk}", "row": f"filler{j}", "label": "thinking", "text": f,
                            "file": name, "gen_s": round(time.perf_counter() - t, 2),
                            "dur_s": round(len(wavs[0]) / sr, 2)})


VOICE = "A warm, friendly young woman in her twenties with a soft, clear American accent."


def run_design(results):
    import torch
    from qwen_tts import Qwen3TTSModel
    t = time.perf_counter()
    model = Qwen3TTSModel.from_pretrained(local("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"), device_map="cuda:0",
                                          dtype=torch.bfloat16, attn_implementation="sdpa")
    print(f"voice design load {time.perf_counter() - t:.1f}s")
    model.generate_voice_design(text="Warm up.", language="English", instruct=VOICE)
    for i, (label, text) in enumerate(LINES):
        ins = VOICE + " " + instruct_for(label)
        t = time.perf_counter()
        wavs, sr = model.generate_voice_design(text=text, language="English", instruct=ins)
        gen = time.perf_counter() - t
        name = f"design_{i}.wav"
        sf.write(OUT / name, wavs[0], sr)
        print(f"  design  {label:22} {len(wavs[0]) / sr:4.1f}s audio in {gen:4.1f}s  | {ins}")
        results.append({"engine": "Qwen3-TTS VoiceDesign (young woman)", "row": i, "label": label, "text": text,
                        "instruct": ins, "file": name, "gen_s": round(gen, 2), "dur_s": round(len(wavs[0]) / sr, 2)})
    for j, f in enumerate(FILLERS):
        t = time.perf_counter()
        wavs, sr = model.generate_voice_design(text=f, language="English",
                                               instruct=VOICE + " Thinking out loud, hesitating softly.")
        name = f"design_filler{j}.wav"
        sf.write(OUT / name, wavs[0], sr)
        results.append({"engine": "Qwen3-TTS VoiceDesign (young woman)", "row": f"filler{j}", "label": "thinking",
                        "text": f, "file": name, "gen_s": round(time.perf_counter() - t, 2),
                        "dur_s": round(len(wavs[0]) / sr, 2)})


def run_kokoro(results):
    sys.path.insert(0, str(OUT.parent))
    from adapters.tts import KokoroTTS
    tts = KokoroTTS("af_heart")
    for i, (label, text) in enumerate(LINES):
        t = time.perf_counter()
        a = tts.synth(text)
        name = f"kokoro_{i}.wav"
        sf.write(OUT / name, a, 24000)
        results.append({"engine": "Kokoro af_heart (current)", "row": i, "label": label, "text": text,
                        "file": name, "gen_s": round(time.perf_counter() - t, 2), "dur_s": round(len(a) / 24000, 2)})


def write_page(results):
    engines = list(dict.fromkeys(r["engine"] for r in results))
    rows = list(dict.fromkeys(r["row"] for r in results))
    cell = {(r["engine"], r["row"]): r for r in results}
    out = ["<!doctype html><meta charset=utf-8><title>TTS bake-off</title><style>body{font:14px system-ui;"
           "margin:16px}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:6px;vertical-align:top}"
           "audio{width:210px;height:32px}small{color:#777}</style><h2>FriendAlly TTS bake-off</h2>"
           "<p>Same lines, same emotion labels. <small>gen = seconds to generate on this PC</small></p><table><tr><th>line</th>"]
    out += [f"<th>{html.escape(e)}</th>" for e in engines] + ["</tr>"]
    for row in rows:
        first = next(r for r in results if r["row"] == row)
        out.append(f"<tr><td><b>{html.escape(first['label'])}</b><br>{html.escape(first['text'])}</td>")
        for e in engines:
            r = cell.get((e, row))
            out.append("<td>" + (f"<audio controls preload=none src='{r['file']}'></audio><br><small>"
                                 f"gen {r['gen_s']}s / audio {r['dur_s']}s</small>" if r else "–") + "</td>")
        out.append("</tr>")
    out.append("</table>")
    (OUT / "index.html").write_text("\n".join(out), encoding="utf-8")


if __name__ == "__main__":
    which = sys.argv[1:] or ["qwen", "design", "kokoro"]
    db = OUT / "results.json"
    results = [r for r in (json.loads(db.read_text()) if db.exists() else [])
               if not any((w == "design" and "VoiceDesign" in r["engine"]) or
                           (w == "qwen" and r["engine"].startswith("Qwen3-TTS") and "VoiceDesign" not in r["engine"]) or
                           (w == "kokoro" and r["engine"].startswith("Kokoro")) for w in which)]
    if "kokoro" in which:
        run_kokoro(results)
    if "qwen" in which:
        run_qwen(results)
    if "design" in which:
        run_design(results)
    db.write_text(json.dumps(results, indent=1))
    write_page(results)
    print("page:", OUT / "index.html")
