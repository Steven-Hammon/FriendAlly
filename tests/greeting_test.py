"""Acts like the window opening: reports the mic is listening, then prints what she says first.

    set FRIENDALLY_PORT=8775 & .venv\\Scripts\\python tests\\greeting_test.py
"""
import asyncio
import json
import os
import time

import websockets

URL = f"ws://127.0.0.1:{os.environ.get('FRIENDALLY_PORT', '8765')}/ws"


async def main():
    async with websockets.connect(URL, max_size=None) as ws:
        await ws.send(json.dumps({"type": "log", "event": "MIC", "detail": "listening (greeting test)"}))
        t0, said, filler = time.time(), [], None
        while time.time() - t0 < 60:
            raw = await asyncio.wait_for(ws.recv(), 60)
            if isinstance(raw, bytes):
                continue
            m = json.loads(raw)
            if m["type"] == "thinking":
                filler = m.get("filler")
            elif m["type"] == "audio" and m.get("text"):
                said.append(m["text"])
                print(f"  [{time.time() - t0:5.1f}s] {m['text']}")
            elif m["type"] == "audio_end":
                await ws.send(json.dumps({"type": "playback_done", "turn_id": m["turn_id"]}))
                break
        print(f"filler requested: {filler}; she said: {' '.join(said) or '(nothing)'}")


asyncio.run(main())
