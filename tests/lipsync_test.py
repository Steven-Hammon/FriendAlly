"""Drive the lip-sync worker like the app does: load a friend folder, speak a sentence, time it, save frames.

    .venv\\Scripts\\python tests\\lipsync_test.py <friend folder with idle.mp4> ["sentence"]
"""
import asyncio
import base64
import json
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


async def main(folder, text):
    import websockets
    from adapters.tts import KokoroTTS
    audio = KokoroTTS("af_heart").synth(text)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()
    print(f"speech: {len(audio) / 24000:.2f}s")

    t0 = time.perf_counter()
    proc = subprocess.Popen([str(ROOT / ".venv-video/Scripts/python.exe"), str(ROOT / "avatar_studio/lipsync_worker.py"),
                             "--port", "8799"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in proc.stdout:
        print("  worker:", line.rstrip()[:160])
        if '"listening"' in line:
            break
    print(f"worker up in {time.perf_counter() - t0:.1f}s")
    frames = []
    try:
        async with websockets.connect("ws://127.0.0.1:8799", max_size=None) as ws:
            t = time.perf_counter()
            await ws.send(json.dumps({"cmd": "load", "folder": str(folder)}))
            while True:
                m = json.loads(await ws.recv())
                if m["event"] == "progress":
                    if m["pct"] % 25 == 0:
                        print(f"  prep {m['pct']}%")
                    continue
                print("load:", m, f"({time.perf_counter() - t:.1f}s)")
                break
            if m["event"] != "ready":
                return
            for attempt in (1, 2):                        # 2nd run = warm
                t = time.perf_counter()
                first = None
                await ws.send(json.dumps({"cmd": "speak", "turn": attempt, "seq": 0, "start_frame": 10,
                                          "sample_rate": 24000, "pcm": base64.b64encode(pcm).decode()}))
                while True:
                    msg = await ws.recv()
                    if isinstance(msg, bytes):
                        first = first or time.perf_counter() - t
                        n = struct.unpack(">I", msg[:4])[0]
                        if attempt == 2:
                            frames.append((json.loads(msg[4:4 + n]), msg[4 + n:]))
                        continue
                    e = json.loads(msg)
                    if e["event"] in ("done", "error"):
                        print(f"run {attempt}: {e} first frame after {first and round(first, 2)}s")
                        break
    finally:
        proc.kill()
    if frames:
        import io
        from PIL import Image
        picks = [frames[i] for i in np.linspace(0, len(frames) - 1, 8).astype(int)]
        imgs = [Image.open(io.BytesIO(j)).convert("RGB") for _, j in picks]
        w, h = imgs[0].size
        crops = [im.crop((int(w * .25), int(h * .12), int(w * .75), int(h * .40))) for im in imgs]
        sheet = Image.new("RGB", (crops[0].width * len(crops), crops[0].height))
        for i, cimg in enumerate(crops):
            sheet.paste(cimg, (i * crops[0].width, 0))
        out = ROOT / "runtime_test" / "lipsync_sheet.png"
        sheet.save(out)
        print("saved", out, f"({len(frames)} frames)")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]).resolve(),
                     sys.argv[2] if len(sys.argv) > 2 else "Oh hi! It's so lovely to see you again, how was your day?"))
