"""The whole recall pipeline (imagine -> find by meaning + words -> score -> recalled) on the benchmark's big memory
files: for each of the 30 planted memories, does it reach the conversation? Uses the app's subconscious code.

    .venv\\Scripts\\python tests\\recall_scale.py runtime_test/membench/mem_2000_tags_gp.sqlite [--plain-words]
"""
import asyncio
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from adapters.llm import OllamaLLM  # noqa: E402
from core.memory import Memory  # noqa: E402
from core.subconscious import Subconscious  # noqa: E402
from memory_bench import PLANTED  # noqa: E402
from recall_offline import St  # noqa: E402


async def main(db, smart=True):
    cfg = yaml.safe_load((ROOT / "config.default.yaml").read_text(encoding="utf-8"))
    cfg["character"]["name"] = "Poppy"
    cfg["emotion"]["available"] = ["neutral", "happy", "sad", "worried", "excited", "confused", "scared", "love"]
    cfg["emotion"]["intensity"] = []
    cfg["memory"]["search"]["smart"] = smart
    cfg["recall"]["embed_model"] = "embeddinggemma:300m"
    for arg in sys.argv:
        if arg.startswith("--k="):
            cfg["memory"]["candidate_count"] = int(arg[4:])
        if arg.startswith("--meaning="):
            cfg["memory"]["search"]["by_meaning"] = int(arg[10:])
    mem = Memory(db)
    sub = Subconscious(lambda: cfg, OllamaLLM(), mem, St())
    found, cand, times = 0, 0, []
    for target, *_, said in PLANTED:
        sub.reset_utterance()
        t0 = time.perf_counter()
        await sub.update(said, [], why="final")
        times.append(time.perf_counter() - t0)
        got = [m["memory"] for m in sub.recalled]
        in_cands = any(c["memory"] == target for c in sub.candidates)
        found += target in got
        cand += in_cands
        print(f"{'RECALLED' if target in got else 'found   ' if in_cands else 'missed  '} {said[:45]:45} "
              f"imagined: {sub.search['topic'][:50]!r}  ({len(sub.candidates)} candidates, {times[-1]:.1f}s)", flush=True)
    print(f"\n{Path(db).name} smart={smart}: recalled {found}/30, among the candidates {cand}/30, "
          f"median {sorted(times)[len(times) // 2]:.2f}s per turn")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], "--plain-words" not in sys.argv))
