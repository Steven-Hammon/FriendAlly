"""Memory recall, end to end through a running copy: seeds a few memories, asks about them in different words, and
shows what the search looked for, what it found (by words / by meaning) and what she answered.

    set FRIENDALLY_PORT=8775 & set FRIENDALLY_CHARACTERS=...\\chars
    .venv\\Scripts\\python tests\\recall_test.py <friend id>
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core.memory import Memory  # noqa: E402

PORT = os.environ.get("FRIENDALLY_PORT", "8765")
CHARS = Path(os.environ.get("FRIENDALLY_CHARACTERS", ROOT / "characters"))
SEED = [("person", "The user's sister is called Ann and she lives in Brisbane.", ["sister", "Ann", "Brisbane"]),
        ("place", "The user likes to get coffee at Rosie's cafe near the train station.", ["coffee", "Rosie's", "cafe"]),
        ("object", "The user's dog is a beagle named Biscuit.", ["dog", "beagle", "Biscuit", "pet"]),
        ("event", "The user is running a half marathon in November.", ["half marathon", "running", "November"]),
        ("concept", "The user hates horror movies but loves comedies.", ["movies", "horror", "comedy"])]
# (what you say, the memory that should come up) - mostly in other words than the memory itself
ASK = [("Do you remember my sister's name?", "Ann"),
       ("How's my pup doing, do you think?", "Biscuit"),
       ("I'm so nervous about my big race.", "marathon"),
       ("Where do I usually grab my morning brew?", "Rosie"),
       ("Want to watch something scary tonight?", "horror"),
       ("What's the weather like over there?", None)]


async def say(ws, text):
    await ws.send(json.dumps({"type": "text", "text": text}))
    said, ctx, sub, t0 = [], {}, {}, time.time()
    while time.time() - t0 < 120:
        raw = await asyncio.wait_for(ws.recv(), 120)
        if isinstance(raw, bytes):
            continue
        m = json.loads(raw)
        if m["type"] == "subconscious":
            sub = m
        if m["type"] == "context":
            ctx = m
        if m["type"] in ("audio", "caption") and m.get("text"):
            said.append(m["text"])
        if m["type"] == "audio_end":
            await ws.send(json.dumps({"type": "playback_done", "turn_id": m["turn_id"]}))
            break
        if m["type"] == "state" and m["state"] == "IDLE" and said:
            break
    return sub, ctx, " ".join(said)


async def main(cid):
    mem = Memory(str(CHARS / cid / "data" / "memory.sqlite"))
    if not mem.search(None, "sister Ann", 3)[1]:
        for c, t, k in SEED:
            mem.add(c, t, k)
    hits = 0
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws", max_size=None) as ws:
        for text, want in ASK:
            sub, ctx, reply = await say(ws, text)
            got = ctx.get("memories", [])
            ok = (want is None and not got) or (want is not None and any(want.lower() in g.lower() for g in got))
            hits += ok
            print(f"{'PASS' if ok else 'MISS'} you: {text}\n     looked for: {sub.get('category')}\n"
                  f"     candidates: {len(sub.get('candidates', []))}, recalled: {got}\n     Poppy: {reply}")
            await asyncio.sleep(1)
    print(f"\n{hits}/{len(ASK)} right")
    last = httpx.get(f"http://127.0.0.1:{PORT}/api/prompts/last").json()["last"]
    print("prompt kinds seen:", sorted(last))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "poppy"))
