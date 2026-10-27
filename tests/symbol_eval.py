"""What does the brain write that a voice might not say? Typed messages to the running app that invite symbols
(film titles, percentages, money, times, temperatures, lists, quotes, emoji, actions); every sentence is saved
exactly as the model wrote it (before the voice's clean-up), with the symbols it used.

    .venv\\Scripts\\python tests\\symbol_eval.py <label>
Report: runtime_test/symbol_eval_<label>.json and .md
"""
import asyncio
import collections
import json
import os
import re
import sys
import time
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
PLAIN = re.compile(r"[\w\s\"':;,./!?-]")

PROMPTS = [
    "What's your favourite movie? Tell me the title.",
    "Recommend me three films from the 70s.",
    "What percentage of the ocean is unexplored?",
    "How much does a coffee cost these days?",
    "What time do you usually wake up?",
    "What's the temperature like today where you are?",
    "Give me a quick pancake recipe with the amounts.",
    "What's 15% of 80?",
    "Tell me a joke with a pun.",
    "Show me you being slight happy, do a little action.",
    "What's your favourite book and who wrote it?",
    "Quote a famous line from a movie.",
    "What year did the Titanic sink, and how many people were on it?",
    "List your top three songs.",
    "Send me an emoji that shows how you feel right now.",
    "What's a perfect score in bowling?",
    "How far away is the moon?",
    "Make up an email address for yourself.",
    "Tell me about the TV show Breaking Bad.",
    "Describe what you're doing right now, like a little story.",
]


async def ask(ws, text):
    await ws.send(json.dumps({"type": "text", "text": text}))
    sentences = []
    while True:
        raw = await asyncio.wait_for(ws.recv(), 180)
        if isinstance(raw, bytes):
            continue
        m = json.loads(raw)
        if m["type"] in ("audio", "caption") and m.get("text"):
            sentences.append(m["text"])
        elif m["type"] == "audio_end":
            await ws.send(json.dumps({"type": "playback_done", "turn_id": m["turn_id"]}))
            return sentences
        elif m["type"] == "cancel":
            return sentences


async def main(label):
    rows, symbols = [], collections.Counter()
    async with websockets.connect(f"ws://127.0.0.1:{os.environ.get('FRIENDALLY_PORT', '8765')}/ws", max_size=None) as ws:
        for n, text in enumerate(PROMPTS, 1):
            t0 = time.time()
            sentences = await ask(ws, text)
            used = collections.Counter(ch for s in sentences for ch in s if not PLAIN.match(ch))
            symbols.update(used)
            rows.append({"prompt": text, "sentences": sentences, "symbols": dict(used), "seconds": round(time.time() - t0, 1)})
            print(f"{n:2}. {text[:44]:44} {dict(used) or ''}\n    {' | '.join(sentences)[:300]}", flush=True)
            await asyncio.sleep(3)
    out = ROOT / "runtime_test" / f"symbol_eval_{label}"
    out.with_suffix(".json").write_text(json.dumps({"rows": rows, "symbols": dict(symbols)}, indent=1, ensure_ascii=False),
                                        encoding="utf-8")
    md = [f"# Symbol eval: {label}\n", f"Symbols outside \" ' : ; , . / ! ? - across all replies: {dict(symbols) or 'none'}\n"]
    for r in rows:
        md.append(f"**You:** {r['prompt']}  \n**Reply:** {' '.join(r['sentences'])}  \nsymbols: {r['symbols'] or 'none'}\n")
    out.with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
    print("symbols overall:", dict(symbols))
    print("saved", out.with_suffix(".md"))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "run"))
