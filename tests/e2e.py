"""End-to-end test: acts like the browser. Streams synthetic speech (a different Kokoro voice)
over the WebSocket in real time, with continuous 'mic' silence in between, and checks the replies.

Run with the server already running:  .venv\\Scripts\\python tests\\e2e.py [scenario ...]
Scenarios: turn, bargein, continue, sleep, recall  (default: all)
"""
import asyncio
import os
import base64
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torchaudio.functional as AF
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from adapters.tts import KokoroTTS  # noqa: E402

URL = f"ws://127.0.0.1:{os.environ.get('FRIENDALLY_PORT', '8765')}/ws"
FRAME = 512
_tts = None


def speech(text, voice="am_michael"):
    global _tts
    _tts = _tts or KokoroTTS(voice)
    a = _tts.synth(text, voice=voice)
    a16 = AF.resample(torch.from_numpy(a), 24000, 16000).numpy()
    return (np.clip(a16 * 0.8, -1, 1) * 32767).astype(np.int16)


class Mic:
    """Sends 32 ms frames in real time: queued speech, otherwise faint noise."""

    def __init__(self, ws):
        self.ws, self.queue, self.speaking_until = ws, [], 0

    def say(self, pcm):
        frames = [pcm[i:i + FRAME] for i in range(0, len(pcm) - FRAME + 1, FRAME)]
        self.queue.extend(frames)
        self.speaking_until = time.monotonic() + len(frames) * 0.032
        return len(frames) * 0.032

    async def run(self):
        t = time.monotonic()
        while True:
            frame = self.queue.pop(0) if self.queue else (np.random.randn(FRAME) * 30).astype(np.int16)
            await self.ws.send(frame.tobytes())
            t += 0.032
            await asyncio.sleep(max(0, t - time.monotonic()))


class Client:
    def __init__(self, ws):
        self.ws, self.events, self.t0 = ws, [], time.monotonic()
        self.audio_secs = {}

    async def run(self):
        async for raw in self.ws:
            m = json.loads(raw)
            m["_t"] = time.monotonic()
            if m["type"] == "audio":
                dur = len(base64.b64decode(m["pcm"])) / 2 / m["sample_rate"]
                self.audio_secs[m["turn_id"]] = self.audio_secs.get(m["turn_id"], 0) + dur
                m["pcm"] = f"<{dur:.2f}s>"
            self.events.append(m)
            if m["type"] == "audio_end":     # pretend to play it, then report done
                asyncio.create_task(self.done_later(m["turn_id"], self.audio_secs.get(m["turn_id"], 0)))
            if m["type"] not in ("partial", "subconscious"):
                print(f"  [{m['_t'] - self.t0:6.2f}] {m['type']:12} " +
                      json.dumps({k: v for k, v in m.items() if k not in ('type', '_t')})[:150])
            elif m["type"] == "partial":
                print(f"  [{m['_t'] - self.t0:6.2f}] partial      {m['text'][:100]}")
            else:
                print(f"  [{m['_t'] - self.t0:6.2f}] subconscious {m['emotion']} / {m['category']} "
                      f"cands={len(m['candidates'])} recalled={m['recalled']} ({m['ms']} ms)")

    async def done_later(self, tid, secs):
        await asyncio.sleep(secs)
        await self.ws.send(json.dumps({"type": "playback_done", "turn_id": tid}))

    async def wait_for(self, kind, after, timeout=90, pred=lambda m: True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for m in self.events:
                if m["type"] == kind and m["_t"] >= after and pred(m):
                    return m
            await asyncio.sleep(0.02)
        raise TimeoutError(f"no '{kind}' within {timeout}s")


async def turn(mic, c, text):
    print(f"\n>>> USER: {text}")
    dur = mic.say(speech(text))
    t_start = time.monotonic()
    t_end = t_start + dur
    thinking = await c.wait_for("thinking", t_start)
    first = await c.wait_for("audio", thinking["_t"], pred=lambda m: m["turn_id"] == thinking["turn_id"])
    await c.wait_for("state", first["_t"], pred=lambda m: m["state"] == "IDLE", timeout=60)
    print(f"  => end-of-speech->filler {thinking['_t'] - t_end:.2f}s (includes {1.0:.1f}s silence endpoint), "
          f"end-of-speech->first audio {first['_t'] - t_end:.2f}s")
    return thinking, first


async def scenario_bargein(mic, c):
    print("\n=== BARGE-IN ===")
    t_start = time.monotonic()
    mic.say(speech("Tell me a long story about a dragon who loves baking bread in the mountains."))
    thinking = await c.wait_for("thinking", t_start)
    old = thinking["turn_id"]
    first = await c.wait_for("audio", thinking["_t"], pred=lambda m: m["turn_id"] == old)
    await asyncio.sleep(0.3)
    print(">>> USER interrupts")
    t_int = time.monotonic()
    mic.say(speech("Wait, stop. Actually, what's your favourite colour?"))
    intr = await c.wait_for("interrupt", t_int, timeout=10)
    print(f"  => interrupt sent {intr['_t'] - t_int:.2f}s after user started talking")
    await c.wait_for("state", intr["_t"], pred=lambda m: m["state"] == "IDLE", timeout=90)
    stale = [m for m in c.events if m["type"] == "audio" and m["turn_id"] == old and m["_t"] > intr["_t"]]
    assert not stale, f"STALE AUDIO FROM OLD TURN: {stale}"
    print("  => PASS: no stale audio after interrupt")


async def scenario_continue(mic, c):
    print("\n=== USER PAUSES THEN CONTINUES (turn merge) ===")
    t_start = time.monotonic()
    mic.say(speech("So I was thinking about getting a dog."))
    thinking = await c.wait_for("thinking", t_start)
    await asyncio.sleep(0.1)                      # continue right after the endpoint, before any reply
    mic.say(speech("Maybe a little beagle."))
    ut = await c.wait_for("user_text", thinking["_t"] + 0.2, timeout=30)
    print(f"  => merged user text: {ut['text']!r}")
    await c.wait_for("state", ut["_t"], pred=lambda m: m["state"] == "IDLE", timeout=60)


async def scenario_sleep(c):
    print("\n=== SLEEP / CONSOLIDATION ===")
    t = time.monotonic()
    await c.ws.send(json.dumps({"type": "sleep_now"}))
    await c.wait_for("state", t, pred=lambda m: m["state"] == "SLEEPING", timeout=10)
    rep = await c.wait_for("sleep_report", t, timeout=240)
    print(f"  => sleep report: {rep}")


async def main(which):
    async with websockets.connect(URL, max_size=None) as ws:
        c, mic = Client(ws), Mic(ws)
        tasks = [asyncio.create_task(c.run()), asyncio.create_task(mic.run())]
        speech("warm up")
        await asyncio.sleep(1)
        if which and which[0] == "say":               # e2e.py say "sentence one" "sentence two" ...
            for sentence in which[1:]:
                if sentence == "SLEEP":
                    await scenario_sleep(c)
                    continue
                await turn(mic, c, sentence)
                ctx = [m for m in c.events if m["type"] == "context"][-1]
                print(f"  => emotion {ctx['emotion']}, memories: {ctx['memories']}")
            which = []
        if "turn" in which:
            await turn(mic, c, "Hi Mog, how are you doing today?")
            await turn(mic, c, "My best friend Sarah is moving back to Sydney next year, and I'm going to miss her.")
        if "bargein" in which:
            await scenario_bargein(mic, c)
        if "continue" in which:
            await scenario_continue(mic, c)
        if "sleep" in which:
            await scenario_sleep(c)
        if "recall" in which:
            print("\n=== RECALL ===")
            await turn(mic, c, "I was talking to Sarah again yesterday.")
            ctx = [m for m in c.events if m["type"] == "context"][-1]
            print(f"  => context memories: {ctx['memories']}")
        for t in tasks:
            t.cancel()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or ["turn", "bargein", "continue", "sleep", "recall"]))
