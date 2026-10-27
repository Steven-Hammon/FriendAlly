"""Have a scripted conversation with the running app (typed messages) and save a readable transcript with the
emotion and memories she was given for every reply. Used to compare prompt changes.

    .venv\\Scripts\\python tests\\conversation_eval.py <label>
Transcript: runtime_test/convo_eval_<label>.md
"""
import asyncio
import os
import json
import sys
import time
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent

# (message, what a good friend would do) — the note is for the human reading the transcript.
SCRIPT = [
    ("Hey Mog, how's it going?", "small talk: no memories needed"),
    ("I just got home. Man, today was long.", "empathy / curiosity about the day"),
    ("My boss yelled at me in front of everyone during the meeting.", "emotional: support, not trivia"),
    ("I felt really embarrassed, I just wanted to disappear.", "stay with the feeling"),
    ("Anyway. What do you think I should have for dinner?", "light topic change"),
    ("Maybe pasta. I'm too tired to cook anything fancy.", "normal reaction"),
    ("Do you ever get tired of just sitting on my computer?", "about her, playful"),
    ("Haha fair. Hey, what's the weather like where you are?", "playful, no memories"),
    ("I think I'm going to watch a movie tonight.", "normal reaction"),
    ("Something funny, I need a laugh.", "normal reaction"),
    ("Oh, by the way, do you remember my sister's name?", "MEMORY QUESTION: should use memory"),
    ("And where do I like to get my coffee?", "MEMORY QUESTION: should use memory"),
    ("Thanks. Remember what happened with my boss earlier today?", "OUT-OF-WINDOW recall: boss yelled, embarrassed"),
    ("Yeah. I'm still a bit upset about it honestly.", "emotional continuity"),
    ("Okay, I'm going to go start the movie. Talk later!", "warm goodbye, no memories"),
]


async def main(label):
    out = [f"# Conversation eval: {label}\n"]
    async with websockets.connect(f"ws://127.0.0.1:{os.environ.get('FRIENDALLY_PORT', '8765')}/ws", max_size=None) as ws:
        for n, (text, note) in enumerate(SCRIPT, 1):
            await ws.send(json.dumps({"type": "text", "text": text}))
            ctx, reply, t0 = {}, [], time.time()
            while True:
                raw = await asyncio.wait_for(ws.recv(), 120)
                if isinstance(raw, bytes):
                    continue
                m = json.loads(raw)
                if m["type"] == "context":
                    ctx = m
                elif m["type"] == "audio" and m.get("text"):
                    reply.append(m["text"])
                elif m["type"] == "audio_end":
                    await ws.send(json.dumps({"type": "playback_done", "turn_id": m["turn_id"]}))
                    break
                elif m["type"] == "cancel":
                    break
            mems = ctx.get("memories") or []
            out.append(f"**{n}. You:** {text}  \n*({note})*  \n"
                       f"emotion: `{ctx.get('emotion')}` · memories given: {mems or 'none'}  \n"
                       f"**Mog:** {' '.join(reply)}\n")
            print(f"{n:2}. {text[:50]:50} -> {' '.join(reply)[:90]}")
            await asyncio.sleep(4)          # let the after-reply memory/summary work finish, like a real pause
    path = ROOT / "runtime_test" / f"convo_eval_{label}.md"
    path.write_text("\n".join(out), encoding="utf-8")
    print("saved", path)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "run"))
