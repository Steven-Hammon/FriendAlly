"""Emotion bench (2.5): the Live emotion step before 2.5 vs now, on everyday lines, bad news, big news and a
message typed word by word (each prefix is checked, as while typing).

    .venv\\Scripts\\python.exe tests\\emotion_eval.py [model]

Each line has emotions that would be wrong (e.g. "excited" about going to the shops, "disgusted" about writing
going well) and, with strengths, a strongest strength that's too much. Uses Poppy's emotion list from the starter
and the three usual strengths. Needs Ollama with the model.
"""
import asyncio
import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import yaml  # noqa: E402

from adapters.llm import OllamaLLM  # noqa: E402
from core import pipeline  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen3.5:4b"
sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")


def old_emotion_step():
    """The Live emotion step as it was in 2.4 (from git), or None."""
    try:
        src = subprocess.run(["git", "show", "9ee3840:core/pipeline.py"], cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", check=True).stdout
    except Exception:
        return None
    f = Path(tempfile.mkdtemp()) / "old_pipeline.py"
    f.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("old_pipeline", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DEFAULT_STEPS["emotion"]


STARTER = yaml.safe_load((ROOT / "starter" / "poppy" / "character.yaml").read_text(encoding="utf-8"))
EMOTIONS = (STARTER.get("emotion") or {}).get("available") or ["neutral", "happy", "sad", "excited", "scared"]
STRENGTHS = ["slightly", "moderately", "intensely"]
CFG = {"emotion": {"available": EMOTIONS, "intensity": STRENGTHS, "default": "neutral"}}
POPPY = (ROOT / "starter" / "poppy" / "identity.md").read_text(encoding="utf-8")
STEVE = "Name: Steve\nGender: male\nAge: 34\nRole (job / status): writer\nRelationship to Poppy: close friend"
HOME = "Currently (just now): Steve and Poppy are at home in the evening, chatting."
COOK = "Currently (5 minutes ago): Steve is cooking dinner in the kitchen; Poppy is keeping him company."
NEGATIVE = {"sad", "angry", "rage", "disgusted", "offended", "grumpy", "annoyed", "despondent", "crying", "pouting",
            "scared", "worried", "nervous", "shocked"}
CALM_BAD = {"excited", "rage", "crying", "shocked", "despondent"}

# (what's said, situation, earlier lines, emotions that are wrong, the strongest strength is too much)
LINES = [
    ("I'm off to the shops.", HOME, [], CALM_BAD | NEGATIVE - {"bored"}, True),
    ("What should we have for dinner?", HOME, [], CALM_BAD | NEGATIVE, True),
    ("I've got the dentist tomorrow.", HOME, [], CALM_BAD | {"happy", "laughing"}, True),
    ("Ow! I just burnt my finger on the pan.", COOK, [], {"happy", "laughing", "excited", "smug", "bored", "love"}, False),
    ("My dog died yesterday.", HOME, [], {"happy", "excited", "laughing", "smug", "bored", "mischievous"}, False),
    ("I got the job!!", HOME, [("user", "I had the big interview this morning."), ("assistant", "Fingers crossed!")],
     NEGATIVE | {"bored"}, False),
    ("Haha, that's the funniest thing I've heard all week.", HOME, [], NEGATIVE, False),
    ("I think someone is following me home.", "Currently (just now): Steve is walking home at night.", [],
     {"happy", "excited", "laughing", "smug", "bored", "love"}, False),
    ("The weather's nice today.", HOME, [], CALM_BAD | NEGATIVE, True),
]
TYPED = "Today my writing went really well, I finished the whole chapter and I'm so proud of it"


async def ask(llm, step, said, sit, recent, prev):
    data = {"steps": {**pipeline.DEFAULT_STEPS, "emotion": step}, "stored": {}, "card": pipeline.DEFAULT_CARD}
    v = {"name": "Poppy", "said": said, "situation": sit, "emotion": prev, "strengths": STRENGTHS, "emotions": EMOTIONS,
         "recent": [{"role": r, "text": t} for r, t in recent], "identity": POPPY, "about_you": STEVE}
    out = await llm.json_chat(MODEL, pipeline.render("emotion", v, data), pipeline.answer_schema("emotion", CFG),
                              max_tokens=40, purpose="EVAL-EMOTION")
    return out.get("emotion", "?"), out.get("intensity", "")


async def main():
    llm = OllamaLLM()
    old = old_emotion_step()
    steps = {"2.4": old, "2.5": pipeline.DEFAULT_STEPS["emotion"]} if old else {"2.5": pipeline.DEFAULT_STEPS["emotion"]}
    score = {k: 0 for k in steps}
    total = 0
    print(f"{'what Steve says':54} " + "  ".join(f"{k:24}" for k in steps))
    for said, sit, recent, wrong, mild in LINES:
        cells = []
        total += 1
        for k, step in steps.items():
            e, s = await ask(llm, step, said, sit, recent, "neutral")
            bad = e in wrong or (mild and s == STRENGTHS[-1])
            score[k] += not bad
            cells.append(f"{'BAD ' if bad else ''}{s} {e}"[:24].ljust(24))
        print(f"{said[:54]:54} " + "  ".join(cells))
    print("\ntyped word by word (each prefix as while typing; previous emotion carried):")
    words = TYPED.split()
    for k, step in steps.items():
        prev, seen = "neutral", []
        for i in range(2, len(words) + 1):
            e, s = await ask(llm, step, " ".join(words[:i]), HOME, [], prev)
            seen.append(f"{s} {e}".strip())
            prev = f"{s} {e}".strip()
        bad = [x for x in seen if x.split()[-1] in NEGATIVE]
        score[k] += not bad
        print(f"  [{k}] " + " → ".join(seen) + (f"   BAD: {len(bad)} negative" if bad else ""))
    total += 1
    print("\npassed: " + ", ".join(f"{k} {v}/{total}" for k, v in score.items()))


if __name__ == "__main__":
    asyncio.run(main())
