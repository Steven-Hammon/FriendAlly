"""Recall without the app: the subconscious's real code (imagine -> search by meaning + words -> score) on a
memory file, for a few lines of conversation, with different settings. Quick to iterate on prompts.

    .venv\\Scripts\\python tests\\recall_offline.py <memory.sqlite> [--turns N] [--separate]
"""
import argparse
import asyncio
import copy
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from adapters.llm import OllamaLLM  # noqa: E402
from core import pipeline  # noqa: E402
from core.memory import Memory  # noqa: E402
from core.subconscious import Subconscious  # noqa: E402

LINES = [("Do you remember my sister's name?", "Ann"),
         ("How is my pup doing, do you think?", "Biscuit"),
         ("I'm so nervous about my big race, I really haven't trained enough for it.", "marathon"),
         ("Want to watch something scary tonight?", "horror"),
         ("Do you remember what my cousin's name is?", None),
         ("What's the weather like over there today?", None),
         ("Where do I usually grab my morning brew?", "Rosie"),
         ("I think I'll make some pasta for dinner.", None)]
REPLIES = ["Oh, of course!", "He's probably napping in the sun.", "You'll do great, just pace yourself.",
           "Ooh, maybe something funny instead?", "Hmm, let me think.", "It's lovely and sunny by the waterfall.",
           "That cozy little spot!", "Yum, pasta sounds perfect."]


class St:
    def __init__(self):
        self.d = {}

    def get(self, k, d=None):
        return self.d.get(k, d)

    def set(self, k, v):
        self.d[k] = v


async def main(a):
    cfg = yaml.safe_load((ROOT / "config.default.yaml").read_text(encoding="utf-8"))
    cfg["character"]["name"] = "Poppy"
    cfg["emotion"]["available"] = ["neutral", "happy", "sad", "worried", "excited", "confused", "scared", "love"]
    cfg["emotion"]["intensity"] = []
    cfg["memory"]["search"]["turns"] = a.turns
    if a.separate:
        cfg["recall"]["model"] = "qwen3.5:4b "                # a different name = its own call (same model)
    if a.prompts:
        pipeline.use(a.prompts)
    mem = Memory(a.db)
    sub = Subconscious(lambda: cfg, OllamaLLM(), mem, St())
    t0 = time.perf_counter()
    await sub.backfill()                                     # every memory findable by meaning first
    print(f"fingerprints ready in {time.perf_counter() - t0:.1f} s")
    recent, ok = [], 0
    for (text, want), reply in zip(LINES, REPLIES):
        sub.reset_utterance()
        t0 = time.perf_counter()
        await sub.update(text, recent, why="final")
        ms = (time.perf_counter() - t0) * 1000
        got = [m["memory"] for m in sub.recalled if not m.get("guess")]       # real memories
        guess = [m["memory"] for m in sub.recalled if m.get("guess")]
        hit = (want is None and not got) or (want is not None and any(want.lower() in g.lower() for g in got))
        ok += hit
        print(f"{'PASS' if hit else 'MISS'} {ms:5.0f} ms  {text}\n      imagined: {sub.search['topic']!r}\n"
              f"      candidates: {[c['memory'][:40] for c in sub.candidates]} scores {[round(s, 2) for s in sub.scores]}\n"
              f"      recalled: {got}" + (f"   (imagined: {guess[0]!r})" if guess else ""))
        recent += [{"role": "user", "text": text, "timestamp": "2026-10-11T10:00:00"},
                   {"role": "assistant", "text": reply, "timestamp": "2026-10-11T10:00:05"}]
    print(f"\n{ok}/{len(LINES)} right (turns={a.turns}, separate={a.separate})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--turns", type=int, default=3)
    ap.add_argument("--separate", action="store_true")
    ap.add_argument("--prompts", default="", help="a friend's folder: use their prompts (default: FriendAlly's)")
    asyncio.run(main(ap.parse_args()))
