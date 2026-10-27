"""Client for the lip-sync worker: MuseTalk (avatar_studio/lipsync_worker.py, runs in .venv-video) or MeYouTalk
(its own folder and .venv-qwen, see core/meyoutalk.py). Both speak the same protocol; MeYouTalk also needs the exact
words of each audio clip, a prepared mouth pack (library + calibration) and a quality.

The main app keeps each spoken audio chunk until the browser says which idle-video frame will be on screen when
that chunk starts playing; then it asks the worker for mouth frames starting at that frame and relays the JPEG
frames to the browser. Everything here is optional: if the worker or models are missing, the friend simply
keeps the (silent) idle video while talking.
"""
import asyncio
import base64
import json
import logging
import struct
import os
import re
import subprocess
import sys
from pathlib import Path

from core import meyoutalk
from core.trace import TRACE

log = logging.getLogger("lipsync")


class LipSyncClient:
    def __init__(self, root: Path, port=8766, decoder="fast", batch=8, lip_fps=0, options=None):
        self.root, self.port, self.decoder, self.batch = Path(root), port, decoder, batch
        self.options = dict(options or {})    # Settings > Lip-sync > Advanced
        self.lip_fps = lip_fps                # mouth frames per second (0 = the idle video's rate)
        self.offset_ms = -300        # MuseTalk's mouth is behind its audio: show frames earlier (Settings: timing)
        self.python = self.root / ".venv-video" / "Scripts" / "python.exe"
        self.script = self.root / "avatar_studio" / "lipsync_worker.py"
        self.models = self.root / "avatar_studio" / "MuseTalk" / "models" / "musetalkV15" / "unet.pth"
        self.proc = None
        self.ws = None
        self.reader = None
        self.info = None                      # {"frames", "fps", "w", "h"} of the loaded friend
        self.folder = None
        self.on_frame = None                  # async callback(bytes) -> browser
        self.on_status = None                 # async callback(dict) -> browser
        self.pending = {}                     # (turn, seq) -> (sample_rate, int16 pcm bytes)
        self.preparing = None                 # percent while a new idle video's face is being prepared
        self.previews = {}                    # request id -> future (Settings' mouth preview)
        self.video = None                     # the video the worker's current face was made from
        self.on_reconnect = None              # async callback: load the friend again after a reconnect
        self.stopping = False
        self.error = None                     # why the worker couldn't start (shown next to Save), else None
        self.active_port = port               # the port it actually listens on (another program may hold `port`)
        self._preview_id = 0
        self._loaded = None
        self.engine = "musetalk"              # or "meyoutalk" (use_engine)
        self.engine_root = None               # MeYouTalk's folder
        self.pack = None                      # MeYouTalk: {"library", "calibration", "qualities", "name"}
        self.quality = "standard"             # MeYouTalk: standard / transitions (chosen at load)
        self._load_id = 0
        self.note = ""                        # why the friend uses MuseTalk although MeYouTalk was chosen

    def use_engine(self, engine, engine_root=None):
        """Which worker start() launches. Takes effect at the next start."""
        self.engine = "meyoutalk" if engine == "meyoutalk" else "musetalk"
        self.engine_root = Path(engine_root) if engine_root else None
        if self.engine == "meyoutalk" and self.engine_root:
            self.python = meyoutalk.python(self.engine_root)
            self.script = self.engine_root / "lipsync_worker.py"
        else:
            self.python = self.root / ".venv-video" / "Scripts" / "python.exe"
            self.script = self.root / "avatar_studio" / "lipsync_worker.py"

    @property
    def running_engine(self):
        """The engine of the worker that is running now (None: none)."""
        return self.engine if self.proc and self.proc.returncode is None else None

    def installed(self):
        if self.engine == "meyoutalk":
            return meyoutalk.installed(self.engine_root)
        return self.python.exists() and self.script.exists() and self.models.exists()

    @property
    def ready(self):
        return self.ws is not None and self.info is not None

    async def start(self):
        if not self.installed():
            log.info("lip-sync not installed (models or video venv missing)")
            return False
        if self.proc and self.proc.returncode is None:
            return True
        if self.engine == "musetalk":           # MeYouTalk quits with its parent; never sweep someone else's
            await asyncio.get_running_loop().run_in_executor(None, kill_stale_workers, self.script)
        # Another program may already listen on our port (seen on the 4090: the worker started, couldn't open
        # 8766 and quit, and Settings said "Starting lip-sync..." for ever): use the next free one.
        self.active_port = await asyncio.get_running_loop().run_in_executor(None, free_port, self.port)
        if self.active_port is None:
            self.error = f"no free port from {self.port} to {self.port + PORT_TRIES - 1}"
            log.warning("lip-sync can't start: %s", self.error)
            return False
        if self.engine == "meyoutalk":
            args = ["-u", str(self.script), "--port", str(self.active_port), "--parent-pid", str(os.getpid()),
                    "--lip-fps", "0", "--options", json.dumps({"jpeg_quality": int(self.options.get("jpeg_quality", 90))})]
        else:
            args = [str(self.script), "--port", str(self.active_port), "--decoder", self.decoder,
                    "--batch", str(self.batch), "--lip-fps", str(self.lip_fps or 0), "--parent-pid", str(os.getpid()),
                    "--options", json.dumps(self.options)]
        self.proc = await asyncio.create_subprocess_exec(
            str(self.python), *args, cwd=str(self.script.parent),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        last = ""
        async for raw in self.proc.stdout:                    # wait until it listens (or dies)
            line = raw.decode("utf-8", "replace").strip()
            if '"listening"' in line:
                break
            if line:
                log.info("worker: %s", line[:200])
                last = line
        else:
            self.error = f"the lip-sync worker stopped while starting: {last[:200] or 'no message'}"
            log.warning("lip-sync worker exited during startup")
            TRACE("LIPSYNC", f"ERROR {self.error}")
            return False
        asyncio.create_task(self._drain_stdout())
        self.stopping = False
        await self._connect()
        self.error = None
        log.info("lip-sync worker running on port %d (%s)", self.active_port, self.engine)
        return True

    async def _connect(self):
        import websockets
        # Local connection to our own worker: no keepalive pings (a busy moment must never look like a dead
        # connection; the worker exits with the app anyway).
        self.ws = await websockets.connect(f"ws://127.0.0.1:{self.active_port}", max_size=None,
                                           ping_interval=None)
        self.reader = asyncio.create_task(self._read())

    async def _reconnect(self):
        """The connection dropped but the worker is still running: connect again and reload the friend."""
        for attempt in range(10):
            await asyncio.sleep(1 + attempt)
            if self.stopping or not self.proc or self.proc.returncode is not None:
                return
            try:
                await self._connect()
            except Exception as e:
                log.info("lip-sync reconnect attempt %d failed: %s", attempt + 1, e)
                continue
            log.info("lip-sync reconnected")
            TRACE("LIPSYNC", "reconnected to the worker")
            if self.on_reconnect:
                asyncio.create_task(self.on_reconnect())
            return

    async def _drain_stdout(self):
        async for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                log.info("worker: %s", line[:200])

    async def stop(self):
        self.stopping = True
        self.info, self._loaded = None, None
        self.preparing = None                 # a preparation in the old worker is gone with it
        if self.reader:
            self.reader.cancel()
        if self.ws and self.engine == "meyoutalk":    # let it close its aligner (and its graphics memory) itself
            try:
                await self.ws.send(json.dumps({"cmd": "unload"}))
                await asyncio.sleep(0.5)
            except Exception:
                pass
        if self.ws:
            await self.ws.close()
        self.ws = None
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()
        self.proc = None
        await self._status()

    async def load(self, folder, video=None, look=None):
        """Load (preparing once if needed) a friend's idle video. No idle video -> lip-sync off. Re-preparing
        the SAME video (new mouth zone / size) keeps the current lips working until the new face is ready."""
        if str(video) != str(self.video):
            self.info = None                  # a different video: the old mouth frames would not fit
        self.folder, self.preparing, self.video = str(folder), None, str(video) if video else None
        if not video or not Path(video).exists() or not self.ws:
            self.info = None
            await self._status()
            return
        if self._loaded and not self._loaded.done():
            self._loaded.set_result(False)    # an older load is being replaced
        self.preparing = 0                    # until "ready" (Settings polls while this is set)
        self._loaded = asyncio.get_running_loop().create_future()
        self._load_id += 1
        cmd = {"cmd": "load", "folder": str(folder), "video": str(video), "look": look or {}}
        if self.engine == "meyoutalk":
            if not self.pack:
                self.error = "MeYouTalk has no mouth pack for this idle video"
                self.preparing, self.info = None, None
                self._loaded.set_result(False)
                await self._status()
                return
            cmd.update(load_id=self._load_id, library=self.pack["library"], calibration=self.pack["calibration"],
                       quality=self.quality if self.quality in self.pack["qualities"] else "standard")
        await self.ws.send(json.dumps(cmd))
        try:
            await asyncio.wait_for(asyncio.shield(self._loaded), 600)
        except asyncio.TimeoutError:
            log.warning("lip-sync load timed out")

    async def _read(self):
        try:
            async for msg in self.ws:
                if isinstance(msg, bytes):
                    if self.on_frame:
                        await self.on_frame(msg)
                    continue
                e = json.loads(msg)
                ev = e.get("event")
                if ev in ("ready", "progress", "superseded", "error") and e.get("load_id") not in (None, self._load_id):
                    continue                          # an older load (MeYouTalk numbers them)
                if ev == "ready":
                    # everything it says about itself (MeYouTalk: engine, quality, offset, lead, look defaults...)
                    self.info = {k: v for k, v in e.items() if k != "event"}
                    self.preparing, self.error = None, None
                    TRACE("LIPSYNC", f"ready: {self.info}")
                    await self._status()
                    if self._loaded and not self._loaded.done():
                        self._loaded.set_result(True)
                elif ev == "superseded":
                    if self._loaded and not self._loaded.done():
                        self._loaded.set_result(False)
                elif ev in ("preview", "frame"):
                    fut = self.previews.pop(e.get("id"), None)
                    if fut and not fut.done():
                        fut.set_result(e)
                elif ev == "progress":
                    self.preparing = e.get("pct")
                    await self._status(preparing=e.get("pct"))
                elif ev == "error":
                    log.warning("lip-sync error: %s", e.get("error"))
                    TRACE("LIPSYNC", f"ERROR {e.get('error')}")
                    self.preparing = None
                    if self._loaded and not self._loaded.done():
                        self._loaded.set_result(False)
                    await self._status(error=e.get("error"))
                elif ev == "done":
                    if e.get("skipped"):
                        TRACE("LIPSYNC", f"turn {e['turn']} chunk {e['seq']}: skipped (a newer turn started)")
                    else:
                        TRACE("LIPSYNC", f"turn {e['turn']} chunk {e['seq']}: {e['frames']} frames in {e['seconds']}s "
                                         f"({e['fps']} fps; generating {e.get('gen_s')}s, waiting to send "
                                         f"{e.get('send_wait_s')}s, queued {e.get('queued_s')}s)" +
                                         (f"; first frame {e['first_frame_s']:.2f}s, word timing "
                                          f"{e.get('analysis_s') or 0:.2f}s{' (cached)' if e.get('cache_hit') else ''}, "
                                          f"{e.get('quality')}, {e.get('transition_cues', 0)} transitions"
                                          if e.get("first_frame_s") is not None else ""))
        except Exception as e:
            log.warning("lip-sync connection lost: %s", e)
        if self.stopping:
            return
        self.ws, self.info = None, None
        for fut in list(self.previews.values()):
            if not fut.done():
                fut.set_result({"error": "lip-sync connection lost (reconnecting)"})
        await self._status()
        asyncio.create_task(self._reconnect())

    async def _status(self, **extra):
        if self.on_status:          # the timing is the app's (per engine), whatever the worker reports
            await self.on_status({"type": "lipsync", "ready": self.ready, **(self.info or {}),
                                  "offset_ms": self.offset_ms, "engine": self.engine, **extra})

    async def set_look(self, look):
        """How the mouth is graded and blended (avatar_studio/mouth_look.py); applies to the next frames."""
        if self.ws:
            await self.ws.send(json.dumps({"cmd": "look", "look": look}))

    async def preview(self, look, frame, show_area, sample_rate, pcm_bytes, timeout=60):
        """A still of the mouth on idle frame `frame` with these settings -> JPEG bytes (or raises)."""
        if not self.ready:
            raise RuntimeError("lip-sync isn't ready (no idle video, or it is still being prepared)")
        self._preview_id += 1
        rid = self._preview_id
        fut = asyncio.get_running_loop().create_future()
        self.previews[rid] = fut
        await self.ws.send(json.dumps({"cmd": "preview", "id": rid, "look": look, "frame": int(frame),
                                       "show_area": bool(show_area), "sample_rate": sample_rate,
                                       "pcm": base64.b64encode(pcm_bytes).decode()}))
        try:
            e = await asyncio.wait_for(fut, timeout)
        finally:
            self.previews.pop(rid, None)
        if e.get("error"):
            raise RuntimeError(e["error"])
        return base64.b64decode(e["jpeg"])

    async def frame(self, k, timeout=30):
        """A plain video frame (JPEG bytes) + the detected face box, for marking the mouth zone."""
        if not self.ready:
            raise RuntimeError("lip-sync isn't ready (no idle video, or it is still being prepared)")
        self._preview_id += 1
        rid = self._preview_id
        fut = asyncio.get_running_loop().create_future()
        self.previews[rid] = fut
        await self.ws.send(json.dumps({"cmd": "frame", "id": rid, "frame": int(k)}))
        try:
            e = await asyncio.wait_for(fut, timeout)
        finally:
            self.previews.pop(rid, None)
        if e.get("error"):
            raise RuntimeError(e["error"])
        return e

    def keep_audio(self, turn, seq, sample_rate, pcm_bytes, words=None):
        """words: {"text": the whole sentence this chunk is part of, exactly as spoken, "sentence": its number in
        the reply, "part": this chunk's number within the sentence (0 = the sentence starts here)}; with
        "text_scope": "audio" when the chunk is the whole sentence (MeYouTalk needs that)."""
        if self.ready:
            words = dict(words or {})
            if "text" in words:
                words["text"] = plain_words(words["text"])
            self.pending[(turn, seq)] = (sample_rate, pcm_bytes, words)
            for key in [k for k in self.pending if k[0] < turn - 1]:
                del self.pending[key]

    async def speak(self, turn, seq, start_frame):
        item = self.pending.pop((turn, seq), None)
        if item is None or not self.ready:
            return
        sr, pcm, words = item
        await self.ws.send(json.dumps({"cmd": "speak", "turn": turn, "seq": seq, "start_frame": int(start_frame),
                                       "sample_rate": sr, "pcm": base64.b64encode(pcm).decode(), **words}))

    async def prime(self, clips):
        """Let the worker analyse the thinking sounds in advance: [(sample_rate, int16 bytes, text), ...]."""
        if not self.ready:
            return
        for sr, pcm, text in clips:
            await self.ws.send(json.dumps({"cmd": "prime", "sample_rate": sr, "pcm": base64.b64encode(pcm).decode(),
                                           "text": plain_words(text), "text_scope": "audio"}))

    async def speak_pcm(self, turn, seq, start_frame, sample_rate, pcm_bytes, words=None):
        """Mouth frames for audio the browser already has (e.g. a cached thinking sound; sentence -1)."""
        if not self.ready:
            return
        await self.ws.send(json.dumps({"cmd": "speak", "turn": turn, "seq": seq, "start_frame": int(start_frame),
                                       "sample_rate": sample_rate, "pcm": base64.b64encode(pcm_bytes).decode(),
                                       **(words or {}), "text": plain_words((words or {}).get("text", ""))}))

    async def cancel(self, turn):
        for key in [k for k in self.pending if k[0] <= turn]:
            del self.pending[key]
        if self.ws:
            try:
                await self.ws.send(json.dumps({"cmd": "cancel", "turn": turn}))
            except Exception:
                pass


PORT_TRIES = 30
KOKORO_SAYS = re.compile(r"\[([^\]]*)\]\(/[^)]*/\)")


def plain_words(text):
    """The words as heard, for MeYouTalk's word aligner: Kokoro's pronunciation markup ("[Mm](/ˈəm/)...") becomes
    the word ("Mm..."), and a hyphen between letters a space ("tree-house" is said as "tree house"; the aligner
    rejected the whole sentence)."""
    return re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", " ", KOKORO_SAYS.sub(r"\1", text or ""))



def free_port(first):
    """The first port from `first` nobody listens on (the one in use is logged with its program), or None."""
    import socket
    for port in range(first, first + PORT_TRIES):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                log.warning("port %d is already in use by %s: trying the next one", port, port_owner(port))
                TRACE("LIPSYNC", f"port {port} is already in use by {port_owner(port)}: trying the next one")
    return None


def port_owner(port):
    """Which program listens on a port (for the log), e.g. 'python.exe (C:\\MuseTalk2\\server.py)'."""
    if sys.platform != "win32":
        return "another program"
    cmd = (f"$p = (Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction SilentlyContinue | "
           "Select-Object -First 1).OwningProcess; if ($p) { $w = Get-CimInstance Win32_Process -Filter "
           "\"ProcessId=$p\"; \"$($w.Name) (pid $p): $($w.CommandLine)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                             timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except Exception:
        out = ""
    return out[:300] or "another program"


def frame_header(msg: bytes):
    n = struct.unpack(">I", msg[:4])[0]
    return json.loads(msg[4:4 + n])


def kill_stale_workers(script):
    """Stop MuseTalk workers left over from an earlier run (e.g. an app closed before this fix): only this
    install's own worker script (MeYouTalk's worker has the same file name)."""
    if sys.platform != "win32":
        return
    pattern = str(script).replace("'", "''").replace("[", "`[").replace("]", "`]")
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
           f"Where-Object {{ $_.CommandLine -like '*{pattern}*' }} | "
           "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $_.ProcessId }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.split()
    if out:
        log.info("stopped leftover lip-sync worker(s): %s", ", ".join(out))
