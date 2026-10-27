"""Lip-sync under real load: acts like the browser (spoken turns over the mic, asks for mouth frames for every
reply chunk) and records how long each chunk's frames take, alongside GPU memory (dedicated + spilled-to-RAM).

Run against a test copy on its own port:   set FRIENDALLY_PORT=8775
    set CUDA_VISIBLE_DEVICES=        (so this script's own TTS stays on the CPU)
    .venv\\Scripts\\python tests\\lip_pipeline_test.py
Report: runtime_test/lip_pipeline_<time>.txt
"""
import asyncio
import base64
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.e2e import Mic, speech  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
URL = f"ws://127.0.0.1:{os.environ.get('FRIENDALLY_PORT', '8765')}/ws"
LINES = [
    "Hey Mog, how are you doing today?",
    "Tell me about your favourite kind of weather and why you like it.",
    "That sounds lovely. What would you do on a rainy Sunday afternoon?",
    "I had a really strange dream last night about flying over the ocean.",
    "What do you think dreams like that mean?",
    "Okay, tell me something that made you laugh recently.",
]


def gpu_sampler(out):
    """Every second: dedicated VRAM used (nvidia-smi) and GPU memory spilled into system RAM (shared usage)."""
    smi = subprocess.Popen(["nvidia-smi", "--query-gpu=timestamp,memory.used,utilization.gpu",
                            "--format=csv,noheader", "-l", "1"], stdout=open(out + ".smi", "w"))
    shared = subprocess.Popen(["typeperf", r"\GPU Adapter Memory(*)\Shared Usage",
                               r"\GPU Adapter Memory(*)\Dedicated Usage", "-si", "1"],
                              stdout=open(out + ".shared", "w"))
    return [smi, shared]


async def main():
    stamp = time.strftime("%H%M%S")
    out = str(ROOT / "runtime_test" / f"lip_pipeline_{stamp}")
    procs = gpu_sampler(out)
    t0 = time.monotonic()
    chunks = {}          # (turn, seq) -> dict
    report = []

    def rel():
        return f"{time.monotonic() - t0:7.2f}"

    async with websockets.connect(URL, max_size=None) as ws:
        mic = Mic(ws)
        cur = {"turn": None, "audio_end": None, "secs": 0.0}
        ready = asyncio.Event()

        async def reader():
            async for raw in ws:
                now = time.monotonic()
                if isinstance(raw, bytes):
                    n = struct.unpack(">I", raw[:4])[0]
                    h = json.loads(raw[4:4 + n])
                    c = chunks.get((h["turn"], h["seq"]))
                    if c:
                        c["first"] = c.get("first") or now
                        c["last"], c["frames"] = now, c.get("frames", 0) + 1
                    continue
                m = json.loads(raw)
                if m["type"] == "lipsync" and m.get("ready"):
                    ready.set()
                elif m["type"] == "audio":
                    secs = len(base64.b64decode(m["pcm"])) / 2 / m["sample_rate"]
                    chunks[(m["turn_id"], m["seq"])] = {"asked": now, "secs": secs, "text": m.get("text", "")}
                    cur["turn"], cur["secs"] = m["turn_id"], cur["secs"] + secs
                    await ws.send(json.dumps({"type": "lip_request", "turn_id": m["turn_id"], "seq": m["seq"],
                                              "start_frame": 0}))
                elif m["type"] == "audio_end":
                    cur["audio_end"] = now
                    secs = cur["secs"]
                    cur["secs"] = 0.0

                    async def done(tid=m["turn_id"], s=secs):
                        await asyncio.sleep(s)
                        await ws.send(json.dumps({"type": "playback_done", "turn_id": tid}))
                    asyncio.create_task(done())
                elif m["type"] == "state":
                    report.append(f"{rel()} state {m['state']}")

        tasks = [asyncio.create_task(reader()), asyncio.create_task(mic.run())]
        speech("warm up")
        print("waiting for lip-sync ready...")
        await asyncio.wait_for(ready.wait(), 600)
        await asyncio.sleep(3)
        for line in LINES:
            print(f"{rel()} USER: {line}")
            report.append(f"{rel()} USER: {line}")
            cur["audio_end"] = None
            mic.say(speech(line))
            end = time.monotonic() + 90
            while cur["audio_end"] is None and time.monotonic() < end:
                await asyncio.sleep(0.1)
            # talk again when she has finished (like a real person), even if her mouth frames are behind
            await asyncio.sleep(1.5 + sum(c["secs"] for k, c in chunks.items() if k[0] == cur["turn"]))
        await asyncio.sleep(20)
        for t in tasks:
            t.cancel()
    for p in procs:
        p.terminate()

    lines = ["turn seq  audio_s  first_frame_s  all_frames_s  frames  realtime_x  text"]
    for (turn, seq), c in sorted(chunks.items()):
        first = c.get("first") and c["first"] - c["asked"]
        last = c.get("last") and c["last"] - c["asked"]
        rt = (c["secs"] / last) if last else 0
        lines.append(f"{turn:4} {seq:3} {c['secs']:8.2f} {first or -1:14.2f} {last or -1:13.2f} "
                     f"{c.get('frames', 0):7} {rt:10.2f}  {c['text'][:50]}")
    text = "\n".join(lines + [""] + report)
    Path(out + ".txt").write_text(text, encoding="utf-8")
    print(text)
    print("saved", out + ".txt")


if __name__ == "__main__":
    asyncio.run(main())
