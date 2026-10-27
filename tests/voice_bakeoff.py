"""Voice bake-off: today's voice design vs cloning a designed reference clip (Qwen3-TTS Base), for a consistent voice.

    .venv\\Scripts\\python tests\\voice_bakeoff.py [out_dir]

For the same lines, each method's speech is saved (out_dir/<method>/<n>.wav) with:
  - time to the first audio chunk and to the whole line,
  - voice consistency: the Base model's speaker encoder fingerprints every line; similarity to the chosen
    reference clip (1 = same voice), averaged, and the lowest line.
Methods: design_now (VoiceDesign, temperature 0.7 as now), design_09 (VoiceDesign at the 0.9 "sensible" setting),
clone (1.7B Base, the reference clip, no emotion), clone_emotion (+ the emotion instruction), clone_per_emotion (a
reference clip per emotion, all designed from the same description), clone_xvec (fingerprint only, faster),
clone_small (0.6B Base). Results: out_dir/results.json.
"""
import gc
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from adapters.tts_qwen import direction_for  # noqa: E402
from faster_qwen3_tts import FasterQwen3TTS  # noqa: E402
from huggingface_hub import snapshot_download  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "runtime_test" / "bakeoff")
DESC = "A cute 14-year-old girl."
REF_TEXT = ("Hi, I'm Poppy. I live in a little treehouse by the waterfall, and I love chatting about anything and "
            "everything with my friends.")
LINES = [("neutral", "Oh, hi! I was just sitting by the waterfall, listening to the birds."),
         ("happy", "That's amazing news, I'm so happy for you!"),
         ("sad", "Oh no, I'm really sorry. That must have been so hard."),
         ("laughing", "Why did the frog quit its job? It kept getting hopped on!"),
         ("curious", "Have you ever wondered what the stars would sound like?"),
         ("scared", "Wait, did you hear that noise? I think something's outside."),
         ("annoyed", "Hey, that's not fair at all, you promised!"),
         ("excited", "I spent the whole morning picking blackberries, and the fox kept stealing them from my basket!")]
REF_EMOTIONS = sorted({e for e, _ in LINES})
SR = 24000
SENSIBLE = dict(temperature=0.9, top_k=50, top_p=1.0, repetition_penalty=1.05)


def load(name):
    path = snapshot_download(f"Qwen/{name}", local_files_only=True)
    return FasterQwen3TTS.from_pretrained(path, device="cuda", dtype=torch.bfloat16)


def free(m):
    del m
    gc.collect()
    torch.cuda.empty_cache()


def timed(stream_fn):
    """Run one streaming generation: (audio, first chunk seconds, total seconds)."""
    torch.manual_seed(1234)                      # as FriendAlly does before every sentence
    t0, first, parts = time.perf_counter(), None, []
    for audio, sr, _ in stream_fn():
        first = first or time.perf_counter() - t0
        parts.append(np.asarray(audio, dtype=np.float32))
    return (np.concatenate(parts) if parts else np.zeros(1, np.float32)), first or 0, time.perf_counter() - t0


def save(method, i, audio):
    d = OUT / method
    d.mkdir(parents=True, exist_ok=True)
    sf.write(d / f"{i}.wav", audio, SR)


def run(results, method, fn):
    rows = []
    for _ in fn():                                # warm-up (CUDA graphs) outside the timing
        pass
    for i, (emo, text) in enumerate(LINES):
        audio, first, total = timed(lambda: fn(emo, text))
        save(method, i, audio)
        rows.append({"emotion": emo, "text": text, "first_s": round(first, 3), "total_s": round(total, 2),
                     "audio_s": round(len(audio) / SR, 2)})
        print(f"  {method:18} {emo:9} first {first:.2f}s total {total:.2f}s audio {len(audio) / SR:.1f}s")
    results[method] = {"lines": rows}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    results = {}
    # 1) VoiceDesign: today's voice, the 0.9 setting, and the reference clips (neutral + one per emotion)
    vd = load("Qwen3-TTS-12Hz-1.7B-VoiceDesign")

    def design(temp):
        def fn(emo=None, text=None):
            if emo is None:
                text, emo = "Hello there, it's nice to meet you.", "neutral"
            return vd.generate_voice_design_streaming(text=text, instruct=f"{DESC} {direction_for(emo)}",
                                                      language="English", chunk_size=8, temperature=temp)
        return fn
    run(results, "design_now", design(0.7))
    run(results, "design_09", design(0.9))
    for emo in REF_EMOTIONS:
        audio, _, _ = timed(lambda: vd.generate_voice_design_streaming(
            text=REF_TEXT, instruct=f"{DESC} {direction_for(emo)}", language="English", chunk_size=8, temperature=0.7))
        save("refs", emo, audio)
    free(vd)

    # 2) Base 1.7B: cloning the neutral reference (and per emotion)
    base = load("Qwen3-TTS-12Hz-1.7B-Base")
    ref = str(OUT / "refs" / "neutral.wav")
    prompt_icl = base.model.create_voice_clone_prompt(ref_audio=ref, ref_text=REF_TEXT)
    prompt_xvec = base.model.create_voice_clone_prompt(ref_audio=ref, x_vector_only_mode=True)
    prompts_emo = {e: base.model.create_voice_clone_prompt(ref_audio=str(OUT / "refs" / f"{e}.wav"), ref_text=REF_TEXT)
                   for e in REF_EMOTIONS}

    def clone(prompt_for, instruct=False):
        def fn(emo=None, text=None):
            if emo is None:
                text, emo = "Hello there, it's nice to meet you.", "neutral"
            return base.generate_voice_clone_streaming(
                text=text, language="English", voice_clone_prompt=prompt_for(emo), chunk_size=8,
                instruct=direction_for(emo) if instruct else None, **SENSIBLE)
        return fn
    run(results, "clone", clone(lambda e: prompt_icl))
    run(results, "clone_emotion", clone(lambda e: prompt_icl, instruct=True))
    run(results, "clone_per_emotion", clone(lambda e: prompts_emo[e]))
    run(results, "clone_xvec", clone(lambda e: prompt_xvec))
    free(base)

    # 3) Base 0.6B (smaller, maybe faster)
    small = load("Qwen3-TTS-12Hz-0.6B-Base")
    prompt_small = small.model.create_voice_clone_prompt(ref_audio=ref, ref_text=REF_TEXT)
    run(results, "clone_small", lambda emo=None, text=None: small.generate_voice_clone_streaming(
        text=text or "Hello there, it's nice to meet you.", language="English", voice_clone_prompt=prompt_small,
        chunk_size=8, **SENSIBLE))
    free(small)

    # 4) consistency: the 1.7B Base speaker encoder fingerprints every line; similarity to the neutral reference
    base = load("Qwen3-TTS-12Hz-1.7B-Base")
    enc = base.model.model

    def fingerprint(path):
        a, sr = sf.read(path, dtype="float32")
        e = enc.extract_speaker_embedding(a, sr).float().cpu().numpy().reshape(-1)
        return e / (np.linalg.norm(e) + 1e-9)
    ref_fp = fingerprint(OUT / "refs" / "neutral.wav")
    for method, r in results.items():
        fps = [fingerprint(OUT / method / f"{i}.wav") for i in range(len(LINES))]
        sims = [float(f @ ref_fp) for f in fps]
        pair = [float(fps[a] @ fps[b]) for a in range(len(fps)) for b in range(a + 1, len(fps))]
        for row, s in zip(r["lines"], sims):
            row["similarity"] = round(s, 3)
        r["similarity_mean"] = round(float(np.mean(sims)), 3)
        r["similarity_min"] = round(float(np.min(sims)), 3)
        r["between_lines_mean"] = round(float(np.mean(pair)), 3)
        r["first_s_mean"] = round(float(np.mean([x["first_s"] for x in r["lines"]])), 3)
        r["rtf"] = round(sum(x["total_s"] for x in r["lines"]) / sum(x["audio_s"] for x in r["lines"]), 2)
        print(f"{method:18} like the reference {r['similarity_mean']:.3f} (lowest {r['similarity_min']:.3f}), "
              f"lines alike {r['between_lines_mean']:.3f}, first audio {r['first_s_mean']:.2f}s, "
              f"{r['rtf']:.2f}x real time")
    (OUT / "results.json").write_text(json.dumps({"description": DESC, "ref_text": REF_TEXT, "results": results},
                                                 indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
