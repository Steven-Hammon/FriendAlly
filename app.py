"""FriendAlly - your little local friends. Run: .venv\\Scripts\\python app.py  (or start.bat)"""
import asyncio
import copy
import warnings
import threading
import faulthandler
import atexit
from datetime import datetime
import hashlib
import json
import re
import logging
import os
import shutil
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import soundfile as sf
import uvicorn
import yaml
from fastapi import FastAPI, File, Form, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

VERSION = "2.9.2"
ROOT = Path(__file__).parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
# Library chatter that isn't a problem: Hugging Face asking for a login token when it checks the voice model.
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
warnings.filterwarnings("ignore", message=r".*unauthenticated requests.*")
warnings.filterwarnings("ignore", message=r".*dropout option adds dropout.*")   # Kokoro's model, harmless

from adapters.llm import USED_FILE, OllamaLLM   # noqa: E402
from adapters.stt import make_stt             # noqa: E402
from adapters.tts import VOICES, make_tts     # noqa: E402
from adapters.vad import SileroVAD            # noqa: E402
from core.characters import Characters, normalize_intensities   # noqa: E402
from core import friend_files, meyoutalk, phonon_install, pipeline, situation   # noqa: E402
from core.forgetting_window import process_evicted, read_about_you, write_about_you   # noqa: E402
from core.conversation import Conversation, State   # noqa: E402
from core.lipsync import LipSyncClient         # noqa: E402
from core.memory import Memory                # noqa: E402
from core.orchestrator import Orchestrator    # noqa: E402
from core.subconscious import Subconscious    # noqa: E402
from core.trace import TRACE, forget_old_private_text, trim_log                  # noqa: E402
from adapters.tts_qwen import THINKING as THINKING_STYLE   # noqa: E402
from avatar_studio.make_idle import DEFAULTS as IDLE_DEFAULTS  # noqa: E402  (stdlib-only import)
from avatar_studio.mouth_look import DEFAULT_LOOK as MOUTH_LOOK_DEFAULTS, RANGES as MOUTH_LOOK_RANGES, \
    PREP_KEYS as MOUTH_PREP_KEYS  # noqa: E402

CONFIG = Path(os.environ.get("FRIENDALLY_CONFIG", ROOT / "config.yaml"))     # tests can use their own
RUNTIME = Path(os.environ.get("FRIENDALLY_RUNTIME", ROOT / "runtime"))   # logs, traces, window profile
CHARACTERS = Path(os.environ.get("FRIENDALLY_CHARACTERS", ROOT / "characters")).resolve()   # tests can use a copy
PLACEHOLDER_AVATAR = ROOT / "frontend" / "placeholder_avatar.svg"
FILLERS = ROOT / "cache" / "filler_audio"
RUNTIME.mkdir(exist_ok=True)
FILLERS.mkdir(parents=True, exist_ok=True)

forget_old_private_text(RUNTIME / "trace", RUNTIME / "friendally.log")   # once, from 2.7.8
trim_log(RUNTIME / "friendally.log")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S",
                    handlers=[logging.StreamHandler(), logging.FileHandler(RUNTIME / "friendally.log", "a", "utf-8")])
log = logging.getLogger("app")
for noisy in ("httpx", "urllib3", "phonemizer"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)   # "unauthenticated requests" chatter
warnings.filterwarnings("ignore", message=r".*weight_norm.*", category=FutureWarning)   # Kokoro's library
log.info("==== FriendAlly %s starting %s (pid %d) ====", VERSION, datetime.now().strftime("%Y-%m-%d %H:%M"),
         os.getpid())

# If FriendAlly ever stops unexpectedly, leave a reason behind: native crashes (faulthandler) go to
# runtime/crash.log, uncaught Python errors and the exit itself to friendally.log.
_CRASH_LOG = open(RUNTIME / "crash.log", "a", encoding="utf-8")
_CRASH_LOG.write(f"\n=== started {datetime.now():%Y-%m-%d %H:%M:%S} pid {os.getpid()} ===\n")
_CRASH_LOG.flush()
faulthandler.enable(file=_CRASH_LOG, all_threads=True)
sys.excepthook = lambda t, v, tb: log.critical("uncaught error", exc_info=(t, v, tb))
threading.excepthook = lambda a: log.error("thread %s failed", getattr(a.thread, "name", "?"),
                                           exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
atexit.register(lambda: log.info("FriendAlly is exiting"))


def quiet_disconnects(loop, context):
    """Windows' asyncio reports every browser connection closed mid-way (page change, reload) as a
    ConnectionResetError traceback. That's normal: don't print it."""
    if isinstance(context.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
        return
    loop.default_exception_handler(context)


DEFAULT_CONFIG = ROOT / "config.default.yaml"


def load_cfg():
    """config.yaml (your settings) over config.default.yaml (shipped defaults): options added in a later version
    appear by themselves. The first start makes config.yaml from the defaults."""
    defaults = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8")) if DEFAULT_CONFIG.exists() else {}
    if not CONFIG.exists():
        save_cfg(defaults)
        return defaults
    with open(CONFIG, encoding="utf-8") as f:
        mine = yaml.safe_load(f) or {}
    from core.characters import _merge
    mine.pop("prompts", None)                    # (before 2.0) prompts are per friend now (prompts.json)
    conv = mine.get("conversation") or {}
    if conv.pop("notes_max", None) is not None:  # (before 2.4) Notes became the Current situation, and the 40
        if conv.get("recent_turns") == 40:       # lines the Reply saw became the memory window (80)
            conv["recent_turns"] = 80
        save_cfg(mine)
    return _merge(defaults, mine)


def save_cfg(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)


class AppState:
    """Shared models + the currently loaded friend (their settings, memories and conversation)."""

    def __init__(self):
        self.global_cfg = load_cfg()
        self.chars = Characters(CHARACTERS)
        # Before friends existed, one character's data lived in runtime/: move it into a friend once. A fresh
        # install has none, and starts with no friend (Settings offers the starter friend and explains the rest).
        legacy = any((RUNTIME / n).exists() for n in ("memory.sqlite", "conversation.jsonl", "state.json"))
        migrated = self.chars.migrate_legacy(self.global_cfg, ROOT, RUNTIME) if legacy else None
        try:
            for z in friend_files.zip_removed_folders(self.chars, VERSION):
                log.info("removed friend kept as %s (import it to bring them back)", z.name)
        except Exception as e:
            log.warning("could not zip the removed friends' folders: %s", e)
        if not self.chars.ids():                  # nobody yet: the starter friend moves in and talks straight away
            for src in sorted((ROOT / "starter").glob("*")) if (ROOT / "starter").exists() else []:
                try:
                    cid, name = friend_files.add_starter(self.chars, src)
                except Exception as e:
                    log.warning("could not add the starter friend %s: %s", src.name, e)
                    continue
                if cid:
                    self.global_cfg["active_character"] = self.global_cfg.get("active_character") \
                        if self.global_cfg.get("active_character") in self.chars.ids() else cid
                    save_cfg(self.global_cfg)
                    log.info("starter friend added: %s", name)
        if migrated:
            self.global_cfg["active_character"] = migrated
            save_cfg(self.global_cfg)
        if normalize_intensities(self.global_cfg):
            save_cfg(self.global_cfg)
        try:                                       # friends renamed by an import: their folders follow
            active = self.chars.apply_renames(self.global_cfg.get("active_character"))
            if active != self.global_cfg.get("active_character"):
                self.global_cfg["active_character"] = active
                save_cfg(self.global_cfg)
        except Exception as e:
            log.warning("could not rename a friend's folder: %s", e)
        for cid in self.chars.ids():
            try:
                self.chars.migrate_intensities(cid)
                self.chars.migrate_idle(cid)
            except Exception as e:
                log.warning("could not move %s's idle videos into idle_videos/: %s", cid, e)
        self.llm = OllamaLLM(self.global_cfg["llm"].get("host", "http://localhost:11434"))
        self.llm.num_ctx = int(self.global_cfg["llm"].get("num_ctx", 4096))
        self.vad = self.stt = self.tts = None
        lcfg = self.global_cfg.get("lipsync", {})
        self.lipsync = LipSyncClient(ROOT, int(lcfg.get("port", 8766)), lcfg.get("decoder", "fast"),
                                     int(lcfg.get("batch", 8)), float(lcfg.get("fps", 0) or 0),
                                     lcfg.get("advanced") or {})
        self.lipsync.offset_ms = int(lcfg.get("offset_ms", -300))
        self.memory = None
        cid, ids = self.global_cfg.get("active_character"), self.chars.ids()
        if ids:
            self.load_character(cid if cid in ids else ids[0])
        else:
            self.unload_character()

    def load_character(self, cid):
        """Swap in a friend: their settings, memories, conversation, summary and mood."""
        if self.memory is not None:
            self.memory.db.close()
        self.char_id = cid
        self.cfg = self.chars.effective(self.global_cfg, cid)
        self.data_dir = self.chars.data(cid)
        self.archive_path = self.data_dir / "archive.jsonl"
        self.memory = Memory(str(self.data_dir / "memory.sqlite"))
        self.convo = Conversation(str(self.data_dir / "conversation.jsonl"))
        self.state = State(str(self.data_dir / "state.json"))
        self.subconscious = Subconscious(lambda: self.cfg, self.llm, self.memory, self.state,
                                         roles=lambda: (self.identity().strip(), self.about_you()))
        self._identity = (None, "")
        pipeline.use(self.chars.folder(cid))
        self._migrate_old_prompts(cid)
        self._upgrade_24(cid)
        self._upgrade_prompts(cid)

    def _migrate_old_prompts(self, cid):
        """Before 2.0 a friend's edited prompts were templates in character.yaml: carry over what maps onto the
        Prompt Builder's steps (once), then drop them."""
        over = self.chars.overrides(cid)
        old = over.pop("prompts", None)
        if old is None:
            return
        try:
            folder = self.chars.folder(cid)
            if isinstance(old, dict) and old and not (folder / "prompts.json").exists():
                dropped = pipeline.migrate_old(folder, old)      # their edits; the defaults stay the built-in ones
                log.info("%s's edited prompts moved to the Prompt Builder%s", cid,
                         f" (not carried over, back to the new defaults: {', '.join(dropped)})" if dropped else "")
            self.chars.save_overrides(cid, over)
            self.cfg = self.chars.effective(self.global_cfg, cid)
        except Exception as e:
            log.warning("could not move %s's old prompts over: %s", cid, e)

    def _upgrade_prompts(self, cid):
        """Saved prompts hold every step, so changes to the built-in steps are applied to them once (only where they
        still say the old words): 2.7.9 names both of them the same way in every step, the Judge's tie-breaker,
        the reply's memories as many as the Judge kept, two earlier lines with the lines leaving."""
        for name in ("prompts.json", "prompts.default.json"):
            f = self.chars.folder(cid) / name
            try:
                if not f.exists():
                    continue
                d = json.loads(f.read_text(encoding="utf-8"))
                if "2.7.9" in (d.get("upgrades") or []):
                    continue
                pipeline.upgrade_279(d.get("steps") or {})
                d["upgrades"] = list(pipeline.UPGRADES)
                f.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
                log.info("%s: %s brought up to 2.7.9", cid, name)
            except Exception as e:
                log.warning("could not upgrade %s's %s: %s", cid, name, e)

    def _upgrade_24(self, cid):
        """2.4 replaced Notes with the Current situation and rebuilt the steps around it: prompts saved before then
        go into a save slot ("Before 2.4") and the friend gets the new steps (their stored entries, such as the
        Rules, stay). The conversation the Reply saw (40 lines) becomes the memory window (80). Checked on every
        load: a friend file from before 2.4 can be imported at any time."""
        try:
            folder = self.chars.folder(cid)
            p = pipeline.Prompts(folder)
            old = {}
            for name in ("prompts.json", "prompts.default.json"):
                f = folder / name
                if f.exists():
                    d = json.loads(f.read_text(encoding="utf-8"))
                    if int(d.get("version") or 1) < pipeline.VERSION:
                        if d.get("steps"):
                            old = old or {k: copy.deepcopy(d[k]) for k in ("steps", "stored", "card") if k in d}
                            d.pop("steps")
                        rules = (d.get("stored") or {}).get("rules")
                        if isinstance(rules, str):         # the Rules name the headings the Reply has now
                            for a, b in pipeline.RULES_RENAMED_24:
                                rules = rules.replace(a, b)
                            d["stored"]["rules"] = rules
                        d["version"] = pipeline.VERSION
                        f.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
                    text = f.read_text(encoding="utf-8")       # 2.5: one name for each of them in every prompt
                    named = text
                    for a, b in (("{name}", "{assistant_name}"), ("{assitant_name}", "{assistant_name}"),
                                 ("{User_name}", "{user_name}")):
                        named = named.replace(a, b)
                    if named != text:
                        f.write_text(named, encoding="utf-8")
            if old:
                free = next((s["n"] for s in p.slots() if s["n"] and not s["used"]), p.SLOTS)
                p.save_slot(free, "Before 2.4", {"steps": old.get("steps") or {}, "stored": old.get("stored") or {},
                                                 "card": old.get("card") or pipeline.DEFAULT_CARD})
                log.info("%s: the prompts from before 2.4 are kept in save slot %d", cid, free)
            over = self.chars.overrides(cid)
            conv = over.get("conversation") or {}
            if conv.pop("notes_max", None) is not None:          # only settings from before 2.4 have it
                if conv.get("recent_turns") == 40:
                    conv["recent_turns"] = 80
                self.chars.save_overrides(cid, over)
                self.cfg = self.chars.effective(self.global_cfg, cid)
            if self.state.get("notes") is not None:
                self.state.data.pop("notes")
                self.state.set("situation", self.state.get("situation") or {})
        except Exception as e:
            log.warning("could not upgrade %s's prompts to 2.4: %s", cid, e)

    def about_you_path(self):
        return self.data_dir / "about_you.md" if self.data_dir else None

    def about_you(self):
        return read_about_you(self.about_you_path())

    def unload_character(self):
        """No friend at all (all removed, or a fresh install): Settings explains how to add one."""
        if self.memory is not None:
            self.memory.db.close()
        self.char_id = None
        self.cfg = copy.deepcopy(self.global_cfg)
        self.data_dir = self.archive_path = None
        self.memory = self.convo = self.state = self.subconscious = None
        self._identity = (None, "")
        pipeline.use(None)

    def identity_path(self):
        if self.char_id is None:
            return None
        return self.chars.folder(self.char_id) / self.cfg["character"].get("identity_file", "identity.md")

    def identity(self):
        path = self.identity_path()
        if path is None:
            return ""
        mtime = path.stat().st_mtime if path.exists() else 0
        if self._identity[0] != mtime:
            self._identity = (mtime, path.read_text(encoding="utf-8") if path.exists() else "")
        return self._identity[1]

    def apply_voice(self):
        """Point the loaded voice at the current friend's voice settings (no model reload)."""
        t = self.cfg["tts"]
        if getattr(self.tts, "kind", "") == "clone":
            ref = reference(self.char_id) if self.char_id else None
            if ref:
                self.tts.set_reference(ref["wav"], ref["text"])
            self.tts.temperature = float(t.get("qwen", {}).get("clone_temperature", 0.9))
            self.tts.emotion = bool(t.get("qwen", {}).get("clone_emotion", True))
        elif hasattr(self.tts, "voice_description"):
            self.tts.voice_description = t.get("qwen", {}).get("voice_description", "").strip()
            self.tts.temperature = float(t.get("qwen", {}).get("temperature", 0.7))
        elif self.tts is not None:
            self.tts.voice, self.tts.speed = t["voice"], float(t["speed"])


def port_is_free(host, port):
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def other_copy(host, port):
    """What answers on FriendAlly's port: {"app": "FriendAlly", "shutting_down": ...}, or None (something else)."""
    import urllib.request
    try:
        return json.loads(urllib.request.urlopen(f"http://{host}:{port}/api/alive", timeout=3).read())
    except Exception:
        return None


if __name__ == "__main__":
    _server = load_cfg()["server"]
    _host, _port = _server["host"], int(_server["port"])
    if not port_is_free(_host, _port):
        # Don't load models, touch the friends' files or open a window that would talk to some other copy.
        other = other_copy(_host, _port)
        if other and other.get("shutting_down"):          # closed a moment ago and still saving: wait for it
            print("  Finishing closing the last FriendAlly (saving what you talked about)...", flush=True)
            for _ in range(240):
                time.sleep(0.5)
                if port_is_free(_host, _port):
                    break
        elif other:                                        # already running: just bring up its window
            import urllib.request
            try:
                urllib.request.urlopen(f"http://{_host}:{_port}/api/open_window", data=b"", timeout=5).read()
                print("  FriendAlly is already running: its window is opening.")
                sys.exit(0)
            except Exception:
                pass
        if not port_is_free(_host, _port):
            try:                               # if the running copy hid its console, show it again
                import urllib.request
                urllib.request.urlopen(f"http://{_host}:{_port}/api/console/show", data=b"", timeout=3).read()
            except Exception:
                pass
            print(f"\n  FriendAlly is already running (port {_port} is in use).\n"
                  f"  Close the other FriendAlly console window first, then start again.\n")
            sys.exit(1)

A = AppState()
TRACE.start(RUNTIME / "trace", A.cfg.get("debug", {}).get("trace", True))
if A.char_id:
    log.info("friend loaded: %s (%s)", A.cfg["character"]["name"], A.char_id)
else:
    log.info("no friend yet: Settings > Friends shows how to add one")
ORCH = Orchestrator(A)
A.lipsync.on_frame = ORCH.send_bytes
A.lipsync.on_status = ORCH.send
A.lipsync.on_reconnect = lambda: load_lips()


def meyou_settings(cfg=None):
    return {"root": "", "quality": "standard", "offset_ms": 0,
            **((cfg or A.cfg).get("lipsync", {}).get("meyoutalk") or {})}


def lip_engine_for(cid):
    """(engine, mouth pack, note) for a friend: MeYouTalk when it's chosen, installed and has a mouth pack for
    their idle video; otherwise MuseTalk (the note says why, for Settings)."""
    lcfg = A.cfg.get("lipsync", {})
    if lcfg.get("engine", "musetalk") != "meyoutalk":
        return "musetalk", None, ""
    root = meyoutalk.engine_root(ROOT, meyou_settings()["root"])
    if not root:
        return "musetalk", None, "MeYouTalk isn't next to FriendAlly (a MeYouTalk folder): using MuseTalk."
    if not meyoutalk.installed(root):
        return "musetalk", None, (f"MeYouTalk ({root.name}) isn't installed yet: run Install-MeYouTalk.ps1 in its "
                                  f"folder. Using MuseTalk.")
    video = A.chars.idle_path(cid) if cid else None
    try:
        pack = meyoutalk.find_pack(root, A.chars.folder(cid), video) if video else None
    except Exception as e:
        log.warning("could not look for a MeYouTalk mouth pack: %s", e)
        pack = None
    if not pack:
        return "musetalk", None, ("MeYouTalk has no mouth pack made for this friend's idle video "
                                  f"({video.name if video else 'none'}): using MuseTalk.")
    return "meyoutalk", pack, ""


def configure_lipsync(cid=None):
    """Point the lip-sync client at this friend's engine (and pack, quality, timing). Returns the engine."""
    lcfg, mcfg = A.cfg.get("lipsync", {}), meyou_settings()
    engine, pack, note = lip_engine_for(cid or A.char_id)
    A.lipsync.use_engine(engine, meyoutalk.engine_root(ROOT, mcfg["root"]))
    A.lipsync.pack, A.lipsync.quality, A.lipsync.note = pack, mcfg["quality"], note
    A.lipsync.offset_ms = int(mcfg["offset_ms"] if engine == "meyoutalk" else lcfg.get("offset_ms", -300))
    return engine


async def start_lipsync():
    """V2 layer 2 (optional): the lip-sync worker (MuseTalk or MeYouTalk) for the current friend's idle video."""
    if not A.cfg.get("lipsync", {}).get("enabled", True):
        return
    try:
        configure_lipsync()
        if await A.lipsync.start():
            await load_lips()
    except Exception as e:
        log.warning("lip-sync unavailable: %s", e)


async def load_lips(cid=None):
    """Load a friend's idle video into the lip-sync worker and pre-analyse their thinking sounds. A friend who
    needs the other engine (MeYouTalk has a mouth pack for them, or not) gets it: the worker is restarted."""
    cid = cid or A.char_id
    if cid is None:                                   # no friend: nothing to prepare
        await A.lipsync.load("", None)
        return
    running = A.lipsync.running_engine
    if configure_lipsync(cid) != running and running is not None:
        TRACE("LIPSYNC", f"{A.cfg['character']['name']} uses {A.lipsync.engine}: restarting the lip-sync")
        await A.lipsync.stop()
        if not await A.lipsync.start():
            return
    video = A.chars.idle_path(cid)
    await A.lipsync.load(A.chars.folder(cid), video, read_look(video))
    await A.lipsync.prime([(*p, t) for t in active_fillers(A.cfg) if (p := filler_pcm(t))])


# ---- startup ------------------------------------------------------------------------
async def ensure_ollama():
    if await A.llm.available():
        return
    exe = shutil.which("ollama") or os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
    log.info("starting Ollama: %s", exe)
    subprocess.Popen([exe, "serve"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(60):
        await asyncio.sleep(0.5)
        if await A.llm.available():
            return
    raise RuntimeError("Ollama is not running and could not be started.")


def filler_dir(tcfg):
    """One cache folder per voice (Kokoro voice+speed, a Qwen voice description, or a cloned voice's clip)."""
    if is_clone(tcfg):
        ref = reference(A.char_id) if A.char_id else None
        key = hashlib.sha1((tcfg["backend"] + (Path(ref["wav"]).read_bytes().hex()[:20000] if ref else "")).encode())
        return FILLERS / ("clone_" + key.hexdigest()[:10])
    if tcfg.get("backend") == "qwen3-tts":
        desc = tcfg.get("qwen", {}).get("voice_description", "")
        return FILLERS / ("qwen_" + hashlib.sha1(desc.encode("utf-8")).hexdigest()[:10])
    return FILLERS / f"{tcfg['voice']}_{float(tcfg['speed']):.2f}"


def filler_file(d, text):
    """Cache by the filler's text (not its position), so edited fillers are re-synthesised."""
    return d / (hashlib.sha1(("v2|" + text).encode("utf-8")).hexdigest()[:12] + ".wav")


def trim_silence(audio, thresh=0.01, margin=0.03, sr=24000):
    """TTS pads clips with silence; trim it so the configured gap between fillers is the real gap."""
    loud = np.flatnonzero(np.abs(audio) > thresh)
    if not len(loud):
        return audio
    m = int(margin * sr)
    return audio[max(0, loud[0] - m):min(len(audio), loud[-1] + m)]


def active_fillers(cfg):
    """Qwen can hum ("Hmm...", "Mmm..."); Kokoro reads everything as words, so it has its own list."""
    return cfg.get("kokoro_fillers" if cfg["tts"].get("backend") == "kokoro" else "fillers", []) or []


def make_fillers():
    if A.tts is None:                               # no voice: no thinking sounds either
        log.info("no voice: no thinking sounds")
        return
    d = filler_dir(A.cfg["tts"])
    d.mkdir(parents=True, exist_ok=True)
    for text in active_fillers(A.cfg):
        path = filler_file(d, text)
        if not path.exists():
            audio = trim_silence(A.tts.synth(text, style=THINKING_STYLE))
            sf.write(path, audio, 24000)
    log.info("fillers ready in %s", d)


_filler_pcm_cache = {}


def filler_pcm(text):
    """(sample_rate, int16 bytes) of a cached thinking sound, for its lip-sync frames."""
    path = filler_file(filler_dir(A.cfg["tts"]), text)
    if not path.exists():
        return None
    key = (str(path), path.stat().st_mtime)
    if key not in _filler_pcm_cache:
        audio, sr = sf.read(str(path), dtype="float32")
        _filler_pcm_cache[key] = (sr, (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return _filler_pcm_cache[key]


A.filler_pcm = filler_pcm


def warm_stt():
    """First real inference is slow (seconds); do it now with real speech, not silence."""
    if A.stt is None:
        return
    if A.tts is None:                               # no voice to make a test sentence: silence will do
        A.stt.transcribe(np.zeros(16000, np.float32))
        return
    speech = A.tts.synth("Hello there, how are you today?")
    speech16 = np.interp(np.arange(0, len(speech), 1.5), np.arange(len(speech)), speech).astype(np.float32)
    A.stt.transcribe(speech16)


async def ensure_embed_model():
    """The embedding model (finds memories by meaning) isn't in Ollama yet, e.g. on a computer set up with an older
    version: download it in the background (~274 MB), then embed the memories. Until then, recall uses words."""
    emb = (A.cfg.get("recall") or {}).get("embed_model") or ""
    if emb:
        have = await A.llm.list_models()
        if emb not in have and f"{emb}:latest" not in have:
            log.info("downloading the embedding model %s (finds memories by meaning)...", emb)
            last = {"pct": -10}

            def progress(pct):
                if pct >= last["pct"] + 10:
                    last["pct"] = pct
                    log.info("  %s: %d%%", emb, pct)
            try:
                await A.llm.pull(emb, progress)
                log.info("embedding model %s ready", emb)
            except Exception as e:
                log.warning("could not download the embedding model %s: %s (recall uses words only)", emb, e)
                return
        try:                                                # load it now: the first search shouldn't wait ~7 s
            from core.subconscious import embed_cpu
            await A.llm.embed(emb, ["warm up"], cpu=embed_cpu(A.cfg), purpose="EMBED-WARM")
        except Exception as e:
            log.warning("could not load the embedding model %s: %s", emb, e)
    if A.char_id is not None:
        await A.subconscious.backfill()                     # memories without an embedding yet


async def load_models():
    loop = asyncio.get_running_loop()
    t0 = time.perf_counter()
    await ensure_ollama()
    warm = asyncio.gather(*(A.llm.warm(m) for m in {A.cfg["llm"]["model"], A.cfg["subconscious"]["model"]}),
                          return_exceptions=True)
    A.vad = await loop.run_in_executor(None, SileroVAD)
    A.tts = await loop.run_in_executor(None, make_voice, A.cfg["tts"])
    await loop.run_in_executor(None, make_fillers)
    stt_cfg = A.cfg["stt"]
    if stt_cfg.get("backend") == "phonon" and not phonon_install.installed():
        # Not downloaded (yet): hear with Qwen3-ASR for now; Settings > Hearing offers the download.
        log.warning("Phonon-2 isn't downloaded: hearing with Qwen3-ASR for now (Settings > Hearing > Download)")
        stt_cfg = {**stt_cfg, "backend": "ollama-asr"}
    A.stt = await loop.run_in_executor(None, make_stt, stt_cfg, A.llm.host)
    await loop.run_in_executor(None, warm_stt)
    await warm
    log.info("all models ready in %.1f s", time.perf_counter() - t0)
    asyncio.create_task(ensure_embed_model())          # finds memories by meaning (downloads it if missing)
    if TRACE.enabled:
        log.info("full trace log: %s", TRACE.path)
    TRACE("STARTUP", f"ready in {time.perf_counter() - t0:.1f} s", config=A.cfg, identity=A.identity())


def allow_microphone(profile, url):
    """Pre-allow the microphone for FriendAlly's own page in its private window profile (what clicking "Allow"
    once would store), instead of the --use-fake-ui-for-media-stream flag that makes Edge show a warning bar.
    If Edge ever ignores this, it simply asks once and remembers the answer."""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    origin = f"{u.scheme}://{u.hostname}:{u.port or 80},*"
    prefs_file = Path(profile) / "Default" / "Preferences"
    try:
        prefs = json.loads(prefs_file.read_text(encoding="utf-8")) if prefs_file.exists() else {}
        mic = prefs.setdefault("profile", {}).setdefault("content_settings", {}).setdefault(
            "exceptions", {}).setdefault("media_stream_mic", {})
        if (mic.get(origin) or {}).get("setting") == 1:
            return
        # Chromium time: microseconds since 1601-01-01
        now = str(int((time.time() + 11644473600) * 1_000_000))
        mic[origin] = {"last_modified": now, "setting": 1}
        prefs_file.parent.mkdir(parents=True, exist_ok=True)
        prefs_file.write_text(json.dumps(prefs), encoding="utf-8")
    except Exception as e:
        log.warning("could not pre-allow the microphone (the window will ask once): %s", e)


WINDOW = {"profile": None}


def close_window():
    """Close FriendAlly's own window (the browser running with FriendAlly's private profile)."""
    profile = WINDOW["profile"] or str(RUNTIME / "window_profile")
    try:
        import psutil
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                if any(f"--user-data-dir={profile}" in a for a in (proc.info["cmdline"] or [])):
                    proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except Exception as e:
        log.warning("could not close the window: %s", e)


BROWSERS = {"chrome": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                       r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
                       r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"],
            "edge": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
                     r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"]}


def window_browser():
    """Chrome if it's installed (its full screen has no title bar of its own), else Edge (always on Windows).
    FRIENDALLY_BROWSER=chrome / edge chooses."""
    order = [os.environ.get("FRIENDALLY_BROWSER", "").lower()] + ["chrome", "edge"]
    for name in dict.fromkeys(n for n in order if n in BROWSERS):
        for c in map(os.path.expandvars, BROWSERS[name]):
            if os.path.exists(c):
                return name, c
    return None, None


# The window needs nothing from the internet: no background downloads (components, the browser's own AI models,
# suggestion and shopping data: the profile reached 390 MB with them).
QUIET_BROWSER = ["--disable-background-networking", "--disable-component-update", "--no-default-browser-check",
                 "--disable-features=OptimizationGuideModelDownloading,OptimizationHintsFetching,"
                 "OptimizationTargetPrediction,OptimizationHints,OnDeviceHeadSuggest"]
BROWSER_EXTRAS = ("component_crx_cache", "optimization_guide_model_store", "OnDeviceHeadSuggestModel", "ProvenanceData",
                  "WasmTtsEngine", "Subresource Filter", "Edge Entity Extraction", "Edge Wallet", "Edge Shopping",
                  "EdgeLanguageDetectionModel")


def tidy_window_profile(profile):
    """Deletes what the browser downloaded for itself before QUIET_BROWSER (only while the window is closed)."""
    extras = [profile / n for n in BROWSER_EXTRAS if (profile / n).exists()]
    if not extras:
        return
    import psutil
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info["name"] or "").lower() in ("chrome.exe", "msedge.exe") and \
                    str(profile).lower() in " ".join(proc.cmdline()).lower():
                return                                   # the window is open: next time
        except (psutil.Error, OSError):
            pass
    for d in extras:
        shutil.rmtree(d, ignore_errors=True)


def open_window(url, fullscreen=None):
    if not A.cfg["server"].get("open_window", True) or os.environ.get("FRIENDALLY_NO_WINDOW"):
        return
    name, exe = window_browser()
    if exe:
        profile = RUNTIME / "window_profile"
        allow_microphone(profile, url)
        tidy_window_profile(profile)
        # Its own profile, no extensions and no account sync: the window needs nothing from the user's
        # browser (synced extensions such as userscript managers showed their own "allow ..." popups here).
        WINDOW["profile"] = str(profile)
        prefs = A.global_cfg.get("app") or {}
        full = bool(prefs.get("fullscreen")) if fullscreen is None else bool(fullscreen)
        # The browser's own full screen, as it comes (its exit button, bars and Esc); FriendAlly adds its own small
        # minimise / window / close icons (frontend) and switches with F11 (core/window_control.py).
        flags = ["--start-fullscreen"] if full else []
        # Videos decoded on the processor: the graphics card's video decoder needs graphics memory, and with the
        # models filling it the emotion / sleeping videos didn't play (only the idle one, already loaded).
        cpu = ["--disable-accelerated-video-decode"] if prefs.get("video_on_processor", True) else []
        # Behind a game or a movie the window keeps its normal speed (the browser slows hidden windows down: late
        # "hmm"s, and the microphone's sound passed on late while the game takes the processor).
        busy = ["--disable-background-timer-throttling", "--disable-renderer-backgrounding"]
        # No video overlay planes: in full screen the browser hands the video to the graphics card as its own
        # plane and switches back whenever something changes over it (the mouth layer, the loop); on some cards
        # each switch blanks the whole screen for one frame (white or dark). Composited normally, it can't.
        steady = ["--disable-direct-composition-video-overlays"]
        subprocess.Popen([exe, f"--app={url}", "--window-size=480,760", f"--user-data-dir={profile}",
                          "--autoplay-policy=no-user-gesture-required", "--no-first-run",
                          "--disable-extensions", "--disable-sync", *QUIET_BROWSER, *busy, *steady, *flags, *cpu])
        WINDOW.update(url=url, browser=name)
        return
    import webbrowser
    webbrowser.open(url)


@asynccontextmanager
async def lifespan(app):
    asyncio.get_running_loop().set_exception_handler(quiet_disconnects)
    start_exit_cleanup()
    lips = asyncio.create_task(start_lipsync())        # load the lip-sync worker alongside everything else
    await load_models()
    bg = asyncio.create_task(ORCH.run_background())
    watchdog = asyncio.create_task(lipsync_watchdog())   # restarts the lips if they die (or after sleep)
    if A.char_id and A.chars.idle_path(A.char_id) and A.cfg.get("lipsync", {}).get("enabled", True):
        try:                                              # open the window once the lips can move too
            await asyncio.wait_for(asyncio.shield(lips), 120)
        except Exception:
            log.warning("lip-sync not ready in time; opening anyway")
    s = A.cfg["server"]
    open_window(f"http://{s['host']}:{s['port']}/")
    yield
    log.info("FriendAlly's server is shutting down (Ctrl+C, the console was closed, or Windows asked it to)")
    bg.cancel()
    watchdog.cancel()


app = FastAPI(lifespan=lifespan)
NO_FRIEND_OK = ("/api/phonon", "/api/ollama", "/api/characters", "/api/imports", "/api/console", "/api/friend", "/api/fillers")


@app.middleware("http")
async def fresh_static(request, call_next):
    """The window's script and styles are checked every time (a quick "not modified" when unchanged): browsers
    otherwise keep an old copy after FriendAlly is updated, and the window runs old code."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def needs_a_friend(request, call_next):
    """With no friend loaded (all removed / fresh install), everything about "the friend" politely says so."""
    p = request.url.path
    if A.char_id is None and (p.startswith("/api/") or p == "/idle" or p.startswith("/idle_videos")) \
            and not p.startswith(NO_FRIEND_OK) and not (p == "/api/settings" and request.method == "GET"):
        return JSONResponse({"error": "no friend yet: add one in Settings > Friends", "no_friend": True}, 409)
    return await call_next(request)


@app.post("/api/welcome_seen")
def welcome_seen():
    """The welcome shows by itself only the first time Settings opens (Help shows it again any time)."""
    A.global_cfg.setdefault("app", {})["welcome_seen"] = True
    save_cfg(A.global_cfg)
    return {"ok": True}


# ---- the Prompt Builder (Settings > Prompts; core/pipeline.py) -----------------------------------------------
def pipeline_context():
    """What every step can use whatever the moment: who the friend is, their settings."""
    from core.subconscious import search_settings
    cfg = A.cfg
    return {"name": cfg["character"]["name"], "identity": A.identity().strip(), "about_you": A.about_you(),
            "max_sentences": cfg["conversation"]["maximum_sentences"],
            "max_keywords": max(1, int(search_settings(cfg)["keywords"])),
            "categories": ", ".join(c_ for c_ in cfg["memory"]["categories"] if c_ != "self"),
            "strengths": list(cfg["emotion"].get("intensity") or [])}


def pipeline_values(step, source="last", pretend=None):
    """The information to preview / test a step with: what it last ran with (or sample information), with each
    live entry's 'pretend' tick: on = use (sample) information, off = pretend it's empty."""
    import copy as _copy
    base = _copy.deepcopy(pipeline.SAMPLE)
    if step == "tidy":
        base.update(pipeline.SAMPLE_TIDY)
    real = pipeline.LAST_VALUES.get(step) if source == "last" else None
    ctx = pipeline_context()
    base = {k: pipeline._fill(x, ctx) if isinstance(x, str) else x for k, x in base.items()}
    v = {**base, **(_copy.deepcopy(real) if real else {}), **ctx}
    if step == "greeting" and real is None and source == "last" and pipeline.LAST_VALUES.get("reply"):
        v.update({k: x for k, x in pipeline.LAST_VALUES["reply"].items() if k in ("recent", "emotion", "situation")})
    for key, on in (pretend or {}).items():
        if not on:
            v[key] = [] if isinstance(base.get(key), list) else ""
            if key == "came_back":
                v["ago"] = ""
        elif not v.get(key):
            v[key] = base.get(key, "")
    if pretend and pretend.get("came_back") is False and pretend.get("just_met") is not False:
        v["just_met"] = True
    return v, real is not None


@app.get("/api/pipeline")
def get_pipeline():
    """Everything Settings > Prompts shows: the steps (current and default), the catalog of entries, what each
    step does, how long each took lately."""
    p_ = pipeline.ACTIVE
    return {"data": p_.current(), "defaults": p_.defaults(), "builtin": {"steps": pipeline.DEFAULT_STEPS,
                                                                         "stored": {"rules": pipeline.DEFAULT_RULES},
                                                                         "card": pipeline.DEFAULT_CARD},
            "steps": [pipeline.STEP_INFO[s[0]] for s in pipeline.STEPS],
            "live": {k: {"label": v[0], "about": v[1]} for k, v in pipeline.LIVE.items()},
            "always": pipeline.ALWAYS,
            "stored_labels": pipeline.STORED_LABELS, "file_stored": list(pipeline.FILE_STORED),
            "placeholders": pipeline.PLACEHOLDERS, "guess_label": pipeline.GUESS_LABEL,
            "identity": A.identity() if A.char_id else "", "about_you": A.about_you() if A.char_id else "",
            "update_about_you": bool(A.cfg["memory"].get("update_about_you", True)) if A.char_id else True,
            "times": pipeline.TIMES, "sent": sorted(pipeline.SENT), "has_last": sorted(pipeline.LAST_VALUES),
            "slots": p_.slots() if A.char_id else []}


@app.post("/api/pipeline")
async def save_pipeline(body: dict):
    """Save prompts: this friend's steps and stored entries (prompts.json; the defaults stay as they are)."""
    if A.char_id is None:
        return JSONResponse({"error": "no friend loaded"}, 400)
    data = pipeline.clean(body.get("data") or {})
    full = pipeline.ACTIVE.current()
    problems = pipeline.check({**full, **data, "steps": {**full["steps"], **data["steps"]}}, pipeline_context())
    if problems:                                       # say which step, so Settings can show it
        step, why = problems[0]
        return JSONResponse({"error": f"{pipeline.STEP_INFO[step]['title']}: {why}. Nothing was saved.",
                             "step": step, "problems": [{"step": s, "why": w} for s, w in problems]}, 400)
    old_card = pipeline.card_id()
    pipeline.ACTIVE.save(data)
    if isinstance(body.get("identity"), str) and body["identity"].strip():
        A.identity_path().write_text(body["identity"].strip() + "\n", encoding="utf-8")
    if pipeline.card_id() != old_card:                  # a new card format: fingerprint every memory again
        asyncio.create_task(A.subconscious.backfill())
    log.info("prompts saved for %s", A.cfg["character"]["name"])
    return {"ok": True, "data": pipeline.ACTIVE.current()}


@app.post("/api/pipeline/slot")
async def save_pipeline_slot(body: dict):
    """Save the prompts on screen into a slot (1-9) with a short name; they're also saved as the ones in use."""
    if A.char_id is None:
        return JSONResponse({"error": "no friend loaded"}, 400)
    r = await save_pipeline({"data": body.get("data") or pipeline.ACTIVE.current()})
    if isinstance(r, JSONResponse):
        return r
    try:
        pipeline.ACTIVE.save_slot(int(body.get("n", 0)), body.get("name") or f"Slot {body.get('n')}",
                                  pipeline.ACTIVE.current())
    except Exception as e:
        return JSONResponse({"error": str(e)}, 400)
    return {"ok": True, "data": pipeline.ACTIVE.current(), "slots": pipeline.ACTIVE.slots()}


@app.post("/api/pipeline/load")
async def load_pipeline_slot(body: dict):
    """Load a slot (0 = the default): it becomes the prompts in use."""
    old_card = pipeline.card_id()
    try:
        pipeline.ACTIVE.load_slot(int(body.get("n", 0)))
    except Exception as e:
        return JSONResponse({"error": str(e)}, 400)
    if pipeline.card_id() != old_card:
        asyncio.create_task(A.subconscious.backfill())
    return {"ok": True, "data": pipeline.ACTIVE.current(), "slots": pipeline.ACTIVE.slots()}


@app.post("/api/pipeline/restore")
async def restore_pipeline():
    """Restore default prompts: back to what this friend arrived with."""
    old_card = pipeline.card_id()
    pipeline.ACTIVE.restore_defaults()
    if pipeline.card_id() != old_card:
        asyncio.create_task(A.subconscious.backfill())
    return {"ok": True, "data": pipeline.ACTIVE.current()}


@app.post("/api/pipeline/preview")
def preview_pipeline(body: dict):
    """A step rendered as it would be sent (with the edits on screen, not yet saved)."""
    step = body.get("step")
    if step not in pipeline.DEFAULT_STEPS:
        return JSONResponse({"error": "no such step"}, 400)
    data = pipeline.clean(body["data"]) if body.get("data") else pipeline.ACTIVE.current()
    full = pipeline.ACTIVE.current()
    data = {**full, **data, "steps": {**full["steps"], **data["steps"]}}
    v, real = pipeline_values(step, body.get("source", "last"), body.get("pretend"))
    msgs = pipeline.render(step, v, data)
    schema = pipeline.answer_schema(step, A.cfg, v)
    chars = sum(len(m["content"]) for m in msgs)
    times = pipeline.TIMES.get(step) or []
    return {"messages": msgs, "schema": schema, "model": pipeline.step_model(step, A.cfg), "real": real,
            "tokens": round(chars / 4), "seconds": round(sum(times) / len(times), 2) if times else None}


@app.get("/api/pipeline/sent")
def pipeline_sent(step: str):
    """What was sent last for a step (and what came back)."""
    return pipeline.SENT.get(step) or {}


@app.post("/api/pipeline/test")
async def test_pipeline(body: dict):
    """Run one step now with the edits on screen (nothing is changed: no memory, note or mood is saved)."""
    step = body.get("step")
    if step not in pipeline.DEFAULT_STEPS:
        return JSONResponse({"error": "no such step"}, 400)
    data = pipeline.clean(body["data"]) if body.get("data") else pipeline.ACTIVE.current()
    full = pipeline.ACTIVE.current()
    data = {**full, **data, "steps": {**full["steps"], **data["steps"]}}
    v, _ = pipeline_values(step, body.get("source", "last"), body.get("pretend"))
    msgs = pipeline.render(step, v, data)
    model = pipeline.step_model(step, A.cfg)
    schema = pipeline.answer_schema(step, A.cfg, v)
    t0 = time.perf_counter()
    try:
        if schema is None:
            conv = A.cfg["conversation"]
            out = ""
            async for piece in A.llm.stream_chat(model, msgs, int(conv["max_reply_tokens"]),
                                                 float(A.cfg["llm"].get("temperature", 0.8)),
                                                 think=A.cfg["llm"].get("think", False), purpose=f"TEST {step}"):
                out += piece
        else:
            if step == "judge" and not v.get("found"):
                return {"output": "(nothing to score)", "seconds": 0, "model": model}
            out = await A.llm.json_chat(model, msgs, schema, temperature=0.1, max_tokens=1000,
                                        purpose=f"TEST {step}")
    except Exception as e:
        return JSONResponse({"error": f"the test didn't work: {e}"}, 400)
    return {"output": out, "seconds": round(time.perf_counter() - t0, 2), "model": model}


@app.post("/api/about_you")
def save_about_you(body: dict):
    """About the User (Settings > Character): the text, and whether your friend may update it."""
    if A.char_id is None:
        return JSONResponse({"error": "no friend loaded"}, 400)
    if isinstance(body.get("text"), str):
        # one line per part (Name:, Gender:, ...): tidy each line, keep the lines
        lines = (" ".join(line.split()) for line in body["text"].splitlines())
        write_about_you(A.about_you_path(), "\n".join(line for line in lines if line))
    if "auto" in body:
        over = A.chars.overrides(A.char_id)
        over.setdefault("memory", {})["update_about_you"] = bool(body["auto"])
        A.chars.save_overrides(A.char_id, over)
        A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    return {"ok": True, "text": A.about_you(), "auto": bool(A.cfg["memory"].get("update_about_you", True))}


PULL_JOB = {"running": False, "model": "", "pct": None, "error": ""}


@app.get("/api/model_info")
async def model_info(name: str):
    """Settings > Brain: does this model think before every answer (slow for talking)? Tested once per model."""
    if name not in await A.llm.list_models():
        return {"name": name, "installed": False}
    return {"name": name, "installed": True, "always_thinks": await A.llm.always_thinks(name)}


@app.get("/api/ollama/pull")
def ollama_pull_status():
    return PULL_JOB


@app.post("/api/ollama/pull")
async def ollama_pull(body: dict):
    """Download any Ollama model by name (Settings > Memory > Get another model), in the background."""
    model = str(body.get("model", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{2,120}", model):
        return JSONResponse({"error": "that doesn't look like an Ollama model name"}, 400)
    if PULL_JOB["running"]:
        return JSONResponse({"error": f"already downloading {PULL_JOB['model']}"}, 409)
    PULL_JOB.update(running=True, model=model, pct=0, error="")

    async def run():
        try:
            await A.llm.pull(model, lambda pct: PULL_JOB.update(pct=pct))
            log.info("downloaded %s into Ollama", model)
        except Exception as e:
            msg = str(e)
            if "newer version of Ollama" in msg:
                msg = "this model needs a newer Ollama: update it from ollama.com/download, then try again"
            PULL_JOB["error"] = msg
            log.warning("could not download %s: %s", model, msg)
        finally:
            PULL_JOB["running"] = False

    asyncio.create_task(run())
    return PULL_JOB


PHONON_JOB = {"running": False, "message": "", "error": ""}


@app.get("/api/phonon")
def phonon_status():
    return {"ready": phonon_install.installed(), **PHONON_JOB}


@app.post("/api/phonon/download")
async def phonon_download():
    """Download + unpack Phonon-2 (~164 MB) in the background; poll /api/phonon."""
    if phonon_install.installed() or PHONON_JOB["running"]:
        return phonon_status()
    PHONON_JOB.update(running=True, message="starting...", error="")

    def run():
        try:
            phonon_install.install(say=lambda m: PHONON_JOB.update(message=m))
        except Exception as e:
            log.warning("Phonon-2 download failed: %s", e)
            PHONON_JOB["error"] = str(e)
        finally:
            PHONON_JOB["running"] = False

    asyncio.get_running_loop().run_in_executor(None, run)
    return phonon_status()


@app.get("/api/friend")
def friend_state():
    return {"has_friend": A.char_id is not None,
            "name": A.cfg["character"]["name"] if A.char_id else None, "version": VERSION,
            "hearing": A.cfg["stt"].get("backend") != "none", "voice": A.cfg["tts"].get("backend") != "none"}


# ---- realtime -------------------------------------------------------------------------
# ---- the console window (start.bat's CMD): optionally hidden while FriendAlly's own window is open ---------
# Hidden console: closing FriendAlly's window closes FriendAlly (people never see a console appear afterwards).
# Visible console: closing the window leaves it to the user to close the console.
CONSOLE = {"close_task": None}
PRESENCE = set()           # Settings (and any other page) say "the window is still open" over /ws/presence


def console_hwnd():
    if sys.platform != "win32":
        return 0
    import ctypes
    return ctypes.windll.kernel32.GetConsoleWindow()


def set_console_visible(visible):
    h = console_hwnd()
    if h:
        import ctypes
        ctypes.windll.user32.ShowWindow(h, 5 if visible else 0)      # SW_SHOW / SW_HIDE


def hide_console_wanted():
    return bool(A.global_cfg.get("server", {}).get("hide_console", False))


atexit.register(set_console_visible, True)          # an error exit shows the console (start.bat pauses on errors)


def window_open():
    return bool(getattr(ORCH, "clients", None)) or bool(PRESENCE)


SHUTDOWN = {"state": None}                  # None, "saving"


async def save_conversation():
    """Everything said that hasn't become memories / About the User yet (normally that happens 40 lines later):
    done now, so "My name is Bob" and closing straight away isn't lost."""
    if A.char_id is None:
        return
    await ORCH.quiet()
    async with ORCH.mem_lock:
        try:
            n = await process_evicted(A.cfg, A.llm, A.memory, A.convo, A.state, A.archive_path, A.identity(),
                                      A.about_you_path(), keep=0)
            TRACE("APP", f"saved the conversation before closing: {n} line(s) processed")
        except Exception as e:
            log.warning("could not save the conversation: %s", e)


def common_values():
    """What any step can use when its own caller doesn't give it (Prompts: entries every step has)."""
    if A.char_id is None:
        return {}
    from core.subconscious import emotion_text
    return {"recent": A.convo.recent(int(A.cfg["conversation"]["recent_turns"])),
            "situation": situation.text(A.state), "emotion": emotion_text(A.subconscious.emotion),
            "identity": A.identity().strip(), "about_you": A.about_you()}


pipeline.COMMON = common_values


SHUTDOWN_LIMIT_S = 120                        # however shutdown gets stuck, FriendAlly is gone after this long


def hard_exit(why):
    """Close at once, from any thread: the lip-sync worker and the window go too (exit_cleanup frees Ollama).
    Nothing said is lost: lines not saved yet stay in the conversation and become memories next time."""
    log.warning("closing FriendAlly now (%s)", why)
    try:
        import psutil
        proc = getattr(A.lipsync, "proc", None)
        if proc is not None and proc.returncode is None:
            worker = psutil.Process(proc.pid)
            for child in worker.children(recursive=True):
                child.kill()
            worker.kill()
    except Exception:
        pass
    close_window()
    os._exit(0)


async def shutdown(why, now=False):
    """Close FriendAlly: say so in the window, save the conversation, then close the window and the app at once.
    now (Close without saving, or Close pressed again while saving): at once."""
    if now or (SHUTDOWN["state"] and why == "Close button"):
        hard_exit("without saving" if now else "Close pressed again while saving")
    if SHUTDOWN["state"]:
        return
    SHUTDOWN["state"] = "saving"
    # A safety net outside the main program: after the computer slept, a save once waited on a model that never
    # answered, and nothing else could close FriendAlly.
    limit = threading.Timer(SHUTDOWN_LIMIT_S, hard_exit, args=(f"shutdown took over {SHUTDOWN_LIMIT_S} s",))
    limit.daemon = True
    limit.start()
    log.info("closing FriendAlly (%s): saving the conversation first", why)
    TRACE("APP", f"shutting down ({why})")
    ORCH.closing = True                          # the mic and typing are ignored from now on
    await ORCH.send({"type": "shutting_down"})
    try:
        await asyncio.wait_for(save_conversation(), timeout=90)
    except asyncio.TimeoutError:
        log.warning("saving took too long: closing anyway")
    try:
        await asyncio.wait_for(A.lipsync.stop(), timeout=10)
    except Exception:
        pass
    close_window()
    os._exit(0)                                    # exit code 0: start.bat closes without pausing


async def close_if_window_closed(delay=8):
    """FriendAlly's window has gone (not just a page reload or a switch to Settings): FriendAlly closes, like any
    normal app, the console too - the conversation saved, the lip-sync workers stopped, the window's browser
    closed, and (exit_cleanup) Ollama's graphics memory freed. Nothing is left running for anyone to clean up."""
    await asyncio.sleep(delay)
    # The window's connection also drops while the computer sleeps, and comes back a little after it wakes: while
    # the window itself is still on screen, it's only reconnecting.
    while not window_open() and await window_still_there():
        await asyncio.sleep(delay)
    if window_open():
        return
    await shutdown("window closed")


async def window_still_there():
    """FriendAlly's own window is still on screen (not the case for a normal browser tab)."""
    from core import window_control
    if not WINDOW["profile"]:
        return False
    h = WINDOW.get("hwnd")
    if h and window_control.alive(h):
        return True
    WINDOW["hwnd"] = await asyncio.get_running_loop().run_in_executor(None, window_control.find, WINDOW["profile"])
    return bool(WINDOW["hwnd"])


def window_gone():
    if CONSOLE["close_task"]:
        CONSOLE["close_task"].cancel()
    CONSOLE["close_task"] = asyncio.create_task(close_if_window_closed()) if not window_open() else None


def window_here():
    if CONSOLE["close_task"]:
        CONSOLE["close_task"].cancel()
        CONSOLE["close_task"] = None


@app.get("/api/alive")
def alive():
    """For a second start of FriendAlly: is this FriendAlly, and is it closing?"""
    return {"app": "FriendAlly", "version": VERSION, "shutting_down": SHUTDOWN["state"] is not None}


@app.post("/api/open_window")
def open_window_again():
    s = A.cfg["server"]
    open_window(f"http://{s['host']}:{s['port']}/")
    return {"ok": True}


@app.post("/api/shutdown")
async def shutdown_now(body: dict = None):
    """The Close button in FriendAlly's window; {"now": true}: Close without saving (on the Shutting down screen)."""
    asyncio.create_task(shutdown("Close button", now=bool((body or {}).get("now"))))
    return {"ok": True}


@app.post("/api/window/{action}")
async def window_action(action: str):
    """The full-screen icons' Minimise and Window, and a double-click on the avatar (Window): the browser's own full
    screen, switched with F11 (a page can't leave it, or minimise its window)."""
    from core import window_control
    loop = asyncio.get_running_loop()
    hwnd = WINDOW.get("hwnd")
    if not window_control.alive(hwnd):                 # found once, then remembered (finding takes ~1 s)
        hwnd = WINDOW["hwnd"] = await loop.run_in_executor(
            None, window_control.find, WINDOW["profile"] or str(RUNTIME / "window_profile"))
    if not hwnd:
        return JSONResponse({"error": "FriendAlly's own window isn't open (a normal browser tab?)"}, 404)
    if action == "minimise":
        await loop.run_in_executor(None, window_control.minimise, hwnd)
    elif action == "fullscreen":
        if not await loop.run_in_executor(None, window_control.toggle_fullscreen, hwnd):
            return JSONResponse({"error": "FriendAlly's window isn't in front"}, 409)
    else:
        return JSONResponse({"error": "unknown window action"}, 400)
    return {"ok": True}


@app.websocket("/ws/presence")
async def presence(ws: WebSocket):
    """Pages other than the main one (Settings) keep this open so FriendAlly knows its window is still there."""
    await ws.accept()
    PRESENCE.add(ws)
    window_here()
    try:
        while (await ws.receive()).get("type") != "websocket.disconnect":
            pass
    except WebSocketDisconnect:
        pass
    finally:
        PRESENCE.discard(ws)
        window_gone()


@app.get("/api/app_prefs")
def app_prefs():
    a = A.global_cfg.get("app") or {}
    return {"fullscreen": bool(a.get("fullscreen", False)), "theme": a.get("theme") or "",
            "video_on_processor": bool(a.get("video_on_processor", True)), "background": bool(a.get("background", False))}


@app.post("/api/app_prefs")
async def app_prefs_set(body: dict):
    """Settings > App: full screen (the video as big as the window, still) and dark mode (theme: dark / light;
    "" follows Windows)."""
    a = A.global_cfg.setdefault("app", {})
    if "fullscreen" in body:
        a["fullscreen"] = bool(body["fullscreen"])
    if "theme" in body:
        a["theme"] = body["theme"] if body["theme"] in ("dark", "light") else ""
    if "video_on_processor" in body:                     # used the next time the window opens
        a["video_on_processor"] = bool(body["video_on_processor"])
    if "background" in body:                             # keeps listening while the window is hidden (at once)
        a["background"] = bool(body["background"])
    save_cfg(A.global_cfg)
    A.cfg.setdefault("app", {}).update(a)
    await ORCH.send({"type": "prefs", **app_prefs()})       # the main window changes at once
    return app_prefs()


@app.get("/api/console")
def console_state():
    return {"hidden": hide_console_wanted(), "available": bool(console_hwnd())}


@app.post("/api/console")
async def console_set(body: dict):
    hidden = bool(body.get("hidden"))
    A.global_cfg.setdefault("server", {})["hide_console"] = hidden
    save_cfg(A.global_cfg)
    A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    set_console_visible(not hidden)                 # applied at once
    return {"ok": True, "hidden": hidden}


@app.post("/api/console/show")
def console_show():
    set_console_visible(True)
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    await ORCH.attach(ws)
    window_here()
    if hide_console_wanted():
        set_console_visible(False)                  # the window is up: the console can go
    await A.lipsync._status()
    if SHUTDOWN["state"]:                          # a window that reconnects while FriendAlly is closing
        await ws.send_json({"type": "shutting_down"})
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if ORCH.ws is ws:                       # never mix microphones from two windows
                    await ORCH.on_audio(msg["bytes"])
            elif msg.get("text"):
                await ORCH.on_client_message(json.loads(msg["text"]))
    except WebSocketDisconnect:
        pass
    finally:
        ORCH.detach(ws)
        window_gone()


# ---- pages & assets ---------------------------------------------------------------------
def page(name):
    """A page with its script and styles addressed by FriendAlly's version (?v=2.3.3): after an update the window
    loads the new ones instead of a copy it kept."""
    html = (ROOT / "frontend" / name).read_text(encoding="utf-8")
    html = re.sub(r'(/static/[\w.-]+\.(?:js|css))"', rf'\1?v={VERSION}"', html)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@app.get("/")
def index():
    return page("index.html")


@app.get("/readme")
def readme_page():
    return FileResponse(ROOT / "frontend" / "readme.html", headers={"Cache-Control": "no-store"})


@app.get("/readme.md")
def readme_text():
    return FileResponse(ROOT / "docs" / "User_Guide.md", media_type="text/plain; charset=utf-8",
                        headers={"Cache-Control": "no-store"})


@app.get("/licences.md")
def licences_text():
    return FileResponse(ROOT / "docs" / "THIRD_PARTY_MODELS.md", media_type="text/plain; charset=utf-8",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/model_licences")
def model_licences_list():
    """The third-party models FriendAlly uses and where each comes from (never what its licence says), with the
    notice and the reminder Settings shows."""
    from core import model_licences
    return {"notice": model_licences.NOTICE, "reminder": model_licences.REMINDER,
            "how_to_find": model_licences.HOW_TO_FIND, "models": model_licences.as_dicts()}


@app.get("/settings")
def settings_page():
    return page("settings.html")


@app.get("/avatar")
def avatar():
    path = A.chars.avatar_path(A.char_id) if A.char_id else None       # no friend: the placeholder
    return FileResponse(path or PLACEHOLDER_AVATAR, headers={"Cache-Control": "no-store"})


@app.get("/idle")
def idle_video():
    """V2 layer 1: the current friend's looping idle video (404 -> the window uses the photo)."""
    p = A.chars.idle_path(A.char_id)
    if p is None:
        return JSONResponse({"error": "no idle video"}, 404)
    return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.get("/avatar/{cid}")
def avatar_of(cid: str):
    if cid not in A.chars.ids():
        return JSONResponse({"error": "no such friend"}, 404)
    return FileResponse(A.chars.avatar_path(cid) or PLACEHOLDER_AVATAR, headers={"Cache-Control": "no-store"})


@app.get("/api/fillers")
def fillers():
    if A.tts is None:                               # no voice: no thinking sounds
        return {"urls": [], "texts": [], "gap_min_ms": 1000, "gap_max_ms": 1500}
    d = filler_dir(A.cfg["tts"])
    ok = [x for x in active_fillers(A.cfg) if filler_file(d, x).exists()]
    timing = A.cfg.get("filler_timing", {})
    return {"urls": [f"/fillers/{d.name}/{filler_file(d, x).name}" for x in ok], "texts": ok,
            "gap_min_ms": int(timing.get("gap_min_ms", 1000)), "gap_max_ms": int(timing.get("gap_max_ms", 1500))}


app.mount("/fillers", StaticFiles(directory=FILLERS), name="fillers")
app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")


# ---- settings -----------------------------------------------------------------------------
def gpu_info():
    """Name and memory of the graphics card (for Settings' quality hints)."""
    if "gpu" not in GPU:
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout.strip().splitlines()[0]
            name, mb = [x.strip() for x in out.rsplit(",", 1)]
            GPU["gpu"] = {"name": name, "mb": int(mb)}
        except Exception:
            GPU["gpu"] = {"name": None, "mb": 0}
    return GPU["gpu"]


GPU = {}


@app.get("/api/settings")
async def get_settings():
    if A.char_id is None:
        return {"no_friend": True, "version": VERSION, "starters": [p.name for p in starter_files()]}
    seen = bool(A.global_cfg.get("app", {}).get("welcome_seen"))
    return {"config": A.cfg, "identity": A.identity(), "voices": VOICES, "character_id": A.char_id,
            "version": VERSION, "gpu": gpu_info(), "welcome_seen": seen, "phonon_ready": phonon_install.installed(),
            "has_idle": A.chars.idle_path(A.char_id) is not None,
            "ollama_models": await A.llm.list_models(), "state": ORCH.state,
            "emotion": A.subconscious.emotion,
            "situation": situation.text(A.state)}


GLOBAL_OWNED = ("app", "server.hide_console", "setup", "active_character")


def keep_global(dest, src, path):
    *parents, last = path.split(".")
    s, d = src, dest
    for k in parents:
        s = s.get(k) if isinstance(s, dict) else None
        d = d.setdefault(k, {})
    if isinstance(s, dict) and last in s:
        d[last] = copy.deepcopy(s[last])


SERVER_OWNED_CHARACTER_KEYS = ("avatar", "idle", "idle_file", "emotion_videos", "sleep_video", "emotion_fade_ms",
                               "emotion_hold_s", "emotion_sound", "emotion_volume", "emotion_after_talk")


@app.post("/api/settings")
async def post_settings(body: dict):
    new, old = body.get("config"), A.cfg
    if not isinstance(new, dict):
        return JSONResponse({"error": "missing config"}, 400)
    loop = asyncio.get_running_loop()
    stt = new.get("stt", {})
    if stt.get("backend") == "faster-whisper" and ":" in str(stt.get("model", "")):
        return JSONResponse({"error": f"'{stt.get('model')}' is an Ollama model name. For faster-whisper use a "
                                      f"Whisper model such as small.en, base.en or large-v3-turbo."}, 400)
    if stt.get("backend") == "phonon" and not phonon_install.installed():
        return JSONResponse({"error": "Phonon-2 isn't downloaded yet: press \"Download Phonon-2\" under Hearing, or "
                                      "choose another Hearing option."}, 400)
    if stt.get("backend") == "ollama-asr" and stt.get("model") not in await A.llm.list_models():
        return JSONResponse({"error": f"Ollama doesn't have '{stt.get('model')}'. Pull it first "
                                      f"(ollama pull {stt.get('model')}) or pick an installed model."}, 400)
    if stt != old["stt"]:
        try:
            new_stt = await loop.run_in_executor(None, make_stt, stt, A.llm.host)
            if new_stt is not None:
                await loop.run_in_executor(None, lambda: new_stt.transcribe(np.zeros(8000, np.float32)))
        except Exception as e:
            log.exception("could not load STT %s", stt)
            return JSONResponse({"error": f"Could not load speech-to-text '{stt.get('model')}': {e}"}, 400)
        A.stt = new_stt
        ost = old["stt"]                            # an Ollama ASR model nobody uses any more: free its memory
        if ost.get("backend") == "ollama-asr" and (stt.get("backend") != "ollama-asr" or stt.get("model") != ost.get("model")):
            await A.llm.unload(ost.get("model"))
            log.info("unloaded %s from Ollama (not used for hearing any more)", ost.get("model"))
    if "identity" in body:
        A.identity_path().write_text(body["identity"].strip() + "\n", encoding="utf-8")
    nt, ot = new["tts"], old["tts"]
    if nt.get("backend") != ot.get("backend") or nt.get("qwen", {}).get("model") != ot.get("qwen", {}).get("model"):
        try:
            A.tts = None                           # free the old voice's GPU memory first
            import gc, torch
            gc.collect()
            torch.cuda.empty_cache()
            A.tts = await loop.run_in_executor(None, make_voice, nt)
        except Exception as e:
            log.exception("could not load TTS %s", nt)
            A.tts = await loop.run_in_executor(None, make_voice, ot)
            return JSONResponse({"error": f"Could not load the voice ({nt.get('backend')}): {e}"}, 400)
    elif A.tts is None:
        pass                                        # no voice
    elif nt.get("backend") == "qwen3-tts":
        A.tts.voice_description = nt.get("qwen", {}).get("voice_description", A.tts.voice_description).strip()
        A.tts.temperature = float(nt.get("qwen", {}).get("temperature", 0.7))
    elif is_clone(nt):                               # the clone's settings change on the fly (no reload)
        A.tts.temperature = float(nt.get("qwen", {}).get("clone_temperature", 0.9))
        A.tts.emotion = bool(nt.get("qwen", {}).get("clone_emotion", True))
    else:
        A.tts.voice, A.tts.speed = nt["voice"], float(nt["speed"])
    current = A.chars.overrides(A.char_id).get("character") or {}
    for k in SERVER_OWNED_CHARACTER_KEYS:                 # saved by their own buttons; this form has an old copy
        new.setdefault("character", {}).pop(k, None)
        if k in current:
            new["character"][k] = current[k]
    new["emotion"] = copy.deepcopy(A.cfg["emotion"])     # owned by Emotions > Update emotions (this form is old)
    new.pop("prompts", None)                              # (before 2.0) prompts now live in prompts.json
    new.setdefault("memory", {})["update_about_you"] = bool(A.cfg["memory"].get("update_about_you", True))
    glob, over = A.chars.split(new, A.global_cfg)       # friend's own settings vs shared settings
    for path in GLOBAL_OWNED:                           # set elsewhere (welcome, console, setup): keep them
        keep_global(glob, A.global_cfg, path)
    save_cfg(glob)
    A.chars.save_overrides(A.char_id, over)
    A.global_cfg = glob
    A.cfg = A.chars.effective(glob, A.char_id)
    A.llm.num_ctx = int(new["llm"].get("num_ctx", 4096))
    nl, ol = new.get("lipsync", {}), old.get("lipsync", {})
    A.lipsync.offset_ms = int(nl.get("offset_ms", -300))
    if nl.get("enabled", True) != ol.get("enabled", True) or nl.get("decoder") != ol.get("decoder") \
            or float(nl.get("fps", 0) or 0) != float(ol.get("fps", 0) or 0) \
            or int(nl.get("batch", 8)) != int(ol.get("batch", 8)) or (nl.get("advanced") or {}) != (ol.get("advanced") or {}):
        A.lipsync.decoder = nl.get("decoder", "fast")
        A.lipsync.lip_fps = float(nl.get("fps", 0) or 0)
        A.lipsync.batch = int(nl.get("batch", 8))
        A.lipsync.options = dict(nl.get("advanced") or {})
        await A.lipsync.stop()                            # restart with the new settings (or stay off)
        asyncio.create_task(start_lipsync())
    await loop.run_in_executor(None, make_fillers)
    for m in set(ollama_models(old)) - set(ollama_models(A.cfg)):     # models nothing uses now: free their memory
        await A.llm.unload(m)
        log.info("unloaded %s from Ollama (not used any more)", m)
    for m in {new["llm"]["model"], new["subconscious"]["model"]} - {old["llm"]["model"], old["subconscious"]["model"]}:
        asyncio.create_task(A.llm.warm(m))
    start_exit_cleanup()                                   # the models to free on exit may have changed
    if (new.get("recall") or {}).get("embed_model") != (old.get("recall") or {}).get("embed_model"):
        asyncio.create_task(ensure_embed_model())          # another embedding model: get it, re-embed the memories
    await ORCH.send({"type": "reload"})
    return {"ok": True}


@app.post("/api/avatar")
async def upload_avatar(file: UploadFile = File(...)):
    ext = Path(file.filename or "avatar.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return JSONResponse({"error": "use a PNG, JPG, WEBP or GIF image"}, 400)
    folder = A.chars.folder(A.char_id)
    for old in folder.glob("avatar.*"):
        old.unlink()
    (folder / f"avatar{ext}").write_bytes(await file.read())
    over = A.chars.overrides(A.char_id)
    over.setdefault("character", {})["avatar"] = f"avatar{ext}"
    A.chars.save_overrides(A.char_id, over)
    A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    await ORCH.send({"type": "reload"})
    return {"ok": True, "avatar": f"avatar{ext}"}


# ---- a friend's voice for cloning: voice/reference.wav (+ .json: what is said in it, how it was made) ----------
def is_clone(tcfg):
    return (tcfg or {}).get("backend") in ("qwen3-clone", "qwen3-clone-small")


def voice_dir(cid):
    return A.chars.folder(cid) / "voice"


def reference(cid):
    """{"wav", "text", "made_from", "made"} or None."""
    d = voice_dir(cid)
    if not (d / "reference.wav").exists() or not (d / "reference.json").exists():
        return None
    try:
        meta = json.loads((d / "reference.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    return {"wav": str(d / "reference.wav"), **meta}


def save_reference(cid, audio, text, made_from):
    d = voice_dir(cid)
    d.mkdir(exist_ok=True)
    sf.write(d / "reference.wav", np.asarray(audio, np.float32), 24000)
    (d / "reference.json").write_text(json.dumps({"text": text, "made_from": made_from,
                                                  "made": time.strftime("%Y-%m-%d %H:%M")}, indent=1),
                                      encoding="utf-8")


def design_takes(description, text, seeds):
    """Voices made from a description, with the voice-design model: the one in use, or loaded for the moment."""
    from adapters.tts_qwen import QwenTTS
    if getattr(A.tts, "kind", "") == "design":
        return A.tts.takes(description, text, seeds)
    tmp = QwenTTS(description)
    try:
        return tmp.takes(description, text, seeds)
    finally:
        del tmp
        import gc, torch
        gc.collect()
        torch.cuda.empty_cache()


def ensure_reference(cid, cfg):
    """A friend set to a cloned voice without a reference clip gets one, once, made from their voice description."""
    ref = reference(cid)
    if ref:
        return ref
    from adapters.tts_qwen import REFERENCE_TEXT
    desc = cfg["tts"].get("qwen", {}).get("voice_description", "") or "A warm, friendly voice."
    starter = ROOT / "starter" / "poppy" / "voice"
    try:                                  # the same description as starter Poppy's voice: her chosen clip
        if json.loads((starter / "reference.json").read_text(encoding="utf-8"))["made_from"]["description"] == desc:
            shutil.copytree(starter, voice_dir(cid), dirs_exist_ok=True)
            return reference(cid)
    except Exception:
        pass
    text = REFERENCE_TEXT.format(name=cfg["character"]["name"])
    log.info("making %s's voice from the description %r (once)", cfg["character"]["name"], desc)
    (seed, audio), = design_takes(desc, text, [1234])
    save_reference(cid, audio, text, {"description": desc, "seed": seed})
    return reference(cid)


def make_voice(tcfg):
    """The voice for the current friend (runs in a worker thread: loading takes a while)."""
    if is_clone(tcfg):
        if A.char_id is None:
            return None
        ref = ensure_reference(A.char_id, A.cfg)
        return make_tts(tcfg, (ref["wav"], ref["text"]))
    return make_tts(tcfg)


def decode_audio(path):
    """Any sound file -> (24 kHz mono float32) via PyAV."""
    import av
    chunks = []
    with av.open(str(path)) as box:
        res = av.AudioResampler(format="flt", layout="mono", rate=24000)
        for frame in box.decode(audio=0):
            for f in res.resample(frame):
                chunks.append(f.to_ndarray().reshape(-1))
        for f in res.resample(None):
            chunks.append(f.to_ndarray().reshape(-1))
    return np.concatenate(chunks) if chunks else np.zeros(0, np.float32)


VOICE_TAKES = RUNTIME / "voice_takes"


@app.get("/api/voice")
def voice_info():
    ref = reference(A.char_id) if A.char_id else None
    return {"engine": A.cfg["tts"].get("backend"), "clone": is_clone(A.cfg["tts"]),
            "reference": {k: v for k, v in (ref or {}).items() if k != "wav"} if ref else None}


@app.get("/api/voice/reference.wav")
def voice_reference_wav():
    ref = reference(A.char_id) if A.char_id else None
    if not ref:
        return JSONResponse({"error": "no voice clip yet"}, 404)
    return FileResponse(ref["wav"], media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.post("/api/voice/takes")
async def voice_takes(body: dict):
    """Make a few versions of a voice from a description, to listen to and pick one (Use this one)."""
    desc = " ".join(str(body.get("description") or "").split())
    if not desc:
        return JSONResponse({"error": "describe the voice first"}, 400)
    from adapters.tts_qwen import REFERENCE_TEXT
    text = REFERENCE_TEXT.format(name=A.cfg["character"]["name"])
    n = max(1, min(4, int(body.get("n", 3))))
    seeds = [int(time.time() * 1000 + i * 7919) % 100000 for i in range(n)]
    loop = asyncio.get_running_loop()
    await ORCH.quiet()
    reload = getattr(A.tts, "kind", "") == "clone"
    try:
        if reload:                                  # make room for the voice-design model for a moment
            A.tts = None
            import gc, torch
            gc.collect()
            torch.cuda.empty_cache()
        takes = await loop.run_in_executor(None, design_takes, desc, text, seeds)
    finally:
        if reload:
            A.tts = await loop.run_in_executor(None, make_voice, A.cfg["tts"])
    shutil.rmtree(VOICE_TAKES, ignore_errors=True)
    VOICE_TAKES.mkdir(parents=True)
    for i, (seed, audio) in enumerate(takes):
        sf.write(VOICE_TAKES / f"{i}.wav", audio, 24000)
    (VOICE_TAKES / "takes.json").write_text(json.dumps({"description": desc, "text": text, "seeds": seeds}),
                                            encoding="utf-8")
    return {"ok": True, "takes": [{"i": i, "seconds": round(len(a) / 24000, 1)} for i, (_, a) in enumerate(takes)]}


@app.get("/api/voice/take/{i}")
def voice_take(i: int):
    f = VOICE_TAKES / f"{int(i)}.wav"
    if not f.exists():
        return JSONResponse({"error": "make the takes again"}, 404)
    return FileResponse(f, media_type="audio/wav", headers={"Cache-Control": "no-store"})


async def use_reference(audio, text, made_from):
    save_reference(A.char_id, audio, text, made_from)
    if getattr(A.tts, "kind", "") == "clone":
        ref = reference(A.char_id)
        await asyncio.get_running_loop().run_in_executor(None, A.tts.set_reference, ref["wav"], ref["text"])
    await asyncio.get_running_loop().run_in_executor(None, make_fillers)     # thinking sounds in the new voice


@app.post("/api/voice/use_take")
async def voice_use_take(body: dict):
    i = int(body.get("i", 0))
    f, meta = VOICE_TAKES / f"{i}.wav", VOICE_TAKES / "takes.json"
    if not f.exists() or not meta.exists():
        return JSONResponse({"error": "make the takes again"}, 404)
    m = json.loads(meta.read_text(encoding="utf-8"))
    audio, _ = sf.read(f, dtype="float32")
    await use_reference(audio, m["text"], {"description": m["description"], "seed": m["seeds"][i]})
    log.info("%s's voice: take %d of %r", A.cfg["character"]["name"], i + 1, m["description"])
    return {"ok": True, **voice_info()}


@app.post("/api/voice/upload")
async def voice_upload(file: UploadFile = File(...)):
    """Advanced: a recording to clone (5-20 s of one person speaking clearly). Returns what FriendAlly heard in it,
    to check before using it."""
    raw = RUNTIME / "voice_upload_raw"
    with open(raw, "wb") as out:
        while chunk := await file.read(1 << 20):
            out.write(chunk)
    try:
        audio = await asyncio.get_running_loop().run_in_executor(None, decode_audio, raw)
    except Exception as e:
        return JSONResponse({"error": f"couldn't read that sound file: {e}"}, 400)
    finally:
        raw.unlink(missing_ok=True)
    if len(audio) < 24000 * 3:
        return JSONResponse({"error": "too short: use 5-20 seconds of clear speech"}, 400)
    audio = audio[:24000 * 20]                          # longer clips only slow every sentence down
    peak = float(np.max(np.abs(audio))) or 1.0
    audio = (audio / peak * 0.9).astype(np.float32)
    sf.write(RUNTIME / "voice_upload.wav", audio, 24000)
    text = ""
    if A.stt is not None:
        try:
            import torch
            import torchaudio.functional as AF
            a16 = AF.resample(torch.from_numpy(audio), 24000, 16000).numpy()
            text = await asyncio.get_running_loop().run_in_executor(None, A.stt.transcribe, a16)
        except Exception as e:
            log.warning("could not write out the recording: %s", e)
    return {"ok": True, "seconds": round(len(audio) / 24000, 1), "text": (text or "").strip()}


@app.get("/api/voice/upload.wav")
def voice_upload_wav():
    f = RUNTIME / "voice_upload.wav"
    if not f.exists():
        return JSONResponse({"error": "upload a recording first"}, 404)
    return FileResponse(f, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.post("/api/voice/use_upload")
async def voice_use_upload(body: dict):
    f = RUNTIME / "voice_upload.wav"
    text = " ".join(str(body.get("text") or "").split())
    if not f.exists():
        return JSONResponse({"error": "upload a recording first"}, 400)
    if not text:
        return JSONResponse({"error": "type what is said in the recording (it guides the cloning)"}, 400)
    audio, _ = sf.read(f, dtype="float32")
    await use_reference(audio, text, {"upload": True})
    log.info("%s's voice: an uploaded recording", A.cfg["character"]["name"])
    return {"ok": True, **voice_info()}


@app.post("/api/preview_voice")
async def preview_voice(body: dict):
    if A.tts is None:
        return JSONResponse({"error": "no voice is selected (Voice engine: None)"}, 400)
    voice, speed = body.get("voice", A.cfg["tts"]["voice"]), float(body.get("speed", 1.0))
    text = body.get("text") or f"Hi, I'm {A.cfg['character']['name']}. It's nice to hear your voice."
    emotion = body.get("emotion") or None

    def run():
        if getattr(A.tts, "kind", "") == "clone":      # the friend's cloned voice
            return A.tts.synth(text, emotion_label=emotion)
        if hasattr(A.tts, "voice_description"):    # Qwen: preview the description typed in Settings
            saved = A.tts.voice_description
            A.tts.voice_description = (body.get("voice_description") or saved).strip()
            try:
                return A.tts.synth(text, emotion_label=emotion)
            finally:
                A.tts.voice_description = saved
        return A.tts.synth(text, voice, speed)
    audio = await asyncio.get_running_loop().run_in_executor(None, run)
    path = RUNTIME / "voice_preview.wav"
    sf.write(path, audio, 24000)
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/memories")
def memories():
    return {"memories": A.memory.all()}


@app.delete("/api/memories/{mem_id}")
def delete_memory(mem_id: int):
    A.memory.delete(mem_id)
    return {"ok": True}


@app.post("/api/start_fresh")
async def start_fresh(body: dict):
    """This friend forgets everything (memories, conversation, summary, mood). Nothing is deleted: the old
    files move to characters/<id>/data/old_<date>/ and can be restored by copying them back."""
    if body.get("confirm") != "START FRESH":
        return JSONResponse({"error": "not confirmed"}, 400)
    await ORCH.quiet()
    async with ORCH.mem_lock:
        backup = A.data_dir / f"old_{time.strftime('%Y%m%d_%H%M%S')}"
        backup.mkdir()
        A.memory.db.close()
        A.memory = None
        for name in ("memory.sqlite", "conversation.jsonl", "archive.jsonl", "conversation_archive.jsonl",
                     "state.json", "about_you.md"):
            if (A.data_dir / name).exists():
                shutil.move(str(A.data_dir / name), str(backup / name))
        A.load_character(A.char_id)
    log.info("started fresh; old data moved to %s", backup)
    TRACE("START-FRESH", f"old memories and conversation moved to {backup}")
    await ORCH.send({"type": "reload"})
    return {"ok": True, "backup": str(backup)}


# ---- idle video studio (V2 layer 1) -------------------------------------------------------------
# The generator is a separate module with its own venv (.venv-video, avatar_studio/make_idle.py).
# While it runs we free the GPU (Ollama models, Qwen voice) and restore everything afterwards.
VIDEO_PY = ROOT / ".venv-video" / "Scripts" / "python.exe"
IDLE_JOB = {"running": False, "stage": "", "pct": 0, "error": None, "seed": None, "seconds": None}


def ollama_models(cfg=None):
    cfg = cfg or A.cfg
    rc = cfg.get("recall") or {}
    stt = cfg["stt"].get("model", "") if cfg["stt"].get("backend") == "ollama-asr" else ""
    return sorted({cfg["llm"]["model"], cfg["subconscious"]["model"], cfg["sleep"]["model"], stt,
                   rc.get("model", ""), rc.get("embed_model", "")} - {""})


EXIT_CLEANUP = {"proc": None}


def start_exit_cleanup():
    """A tiny helper that unloads our Ollama models (~5 GB of GPU memory) once the app ends, however it ends."""
    old = EXIT_CLEANUP["proc"]
    if old and old.poll() is None:
        old.kill()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    EXIT_CLEANUP["proc"] = subprocess.Popen(
        [sys.executable, str(ROOT / "core" / "exit_cleanup.py"), str(os.getpid()), A.llm.host,
         f"--used={USED_FILE}", *ollama_models()],
        creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def free_gpu():
    """Before a big graphics-card job (a mouth pack, an idle video): unload Ollama's models, the voice and a
    hearing model on the card (Whisper). Even small ones matter on a 12 GB card: with them loaded a mouth pack filled the card and
    Windows swapped it to system memory (~3.5 min a shape instead of under one)."""
    for m in ollama_models():
        await A.llm.unload(m)
    import gc, torch
    A.tts = None                                    # a Qwen voice holds 3-5 GB, Kokoro ~0.5
    if type(A.stt).__name__ == "WhisperSTT" and getattr(A.stt, "device", "cuda") != "cpu":
        A.stt = None                                # Whisper on the card (restore_gpu reloads it); Phonon and
                                                    # Ollama's ASR use none, and reloading Phonon isn't needed
    gc.collect()
    torch.cuda.empty_cache()


def hearing_cfg():
    stt_cfg = A.cfg["stt"]
    if stt_cfg.get("backend") == "phonon" and not phonon_install.installed():
        stt_cfg = {**stt_cfg, "backend": "ollama-asr"}
    return stt_cfg


async def restore_gpu():
    loop = asyncio.get_running_loop()
    if A.tts is None:
        A.tts = await loop.run_in_executor(None, make_voice, A.cfg["tts"])
        A.apply_voice()
    if A.stt is None:
        try:
            A.stt = await loop.run_in_executor(None, make_stt, hearing_cfg(), A.llm.host)
        except Exception as e:
            log.warning("couldn't reload the hearing model: %s", e)
    for m in {A.cfg["llm"]["model"], A.cfg["subconscious"]["model"]}:
        asyncio.create_task(A.llm.warm(m))
    await loop.run_in_executor(None, warm_stt)


def idle_settings(cfg):
    """Per-friend studio settings layered over the generator's defaults."""
    s = dict(IDLE_DEFAULTS)
    ch = cfg["character"]
    if ch.get("idle_prompt"):                       # older configs
        s["prompt"] = ch["idle_prompt"]
    s.update({k: v for k, v in (ch.get("idle") or {}).items() if v not in (None, "")})
    return s


async def run_idle_job(cid, photo, s):
    out = A.chars.folder(cid) / "idle_candidate.mp4"
    args = [str(VIDEO_PY), str(ROOT / "avatar_studio" / "make_idle.py"), "--photo", str(photo), "--out", str(out)]
    for k in ("prompt", "negative", "width", "height", "seconds", "fps", "steps", "cfg"):
        args += [f"--{k}", str(s[k])]
    if s.get("seed") not in (None, "", "random"):
        args += ["--seed", str(int(s["seed"]))]
    IDLE_JOB.update(running=True, stage="freeing GPU", pct=1, error=None, seed=None, seconds=None)
    await ORCH.quiet()
    await A.lipsync.stop()
    await free_gpu()
    try:
        if out.exists():
            out.unlink()
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT,
                                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        tail = []
        async for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            try:
                msg = json.loads(line)
                IDLE_JOB.update(stage=msg.get("stage", ""), pct=msg.get("pct") or IDLE_JOB["pct"])
                if msg.get("error"):
                    IDLE_JOB["error"] = msg["error"]
                IDLE_JOB["seed"] = msg.get("seed", IDLE_JOB["seed"])
                IDLE_JOB["seconds"] = msg.get("seconds", IDLE_JOB["seconds"])
            except ValueError:
                tail = (tail + [line])[-8:]           # library noise; keep the last lines for errors
        await proc.wait()
        if proc.returncode != 0 and not IDLE_JOB["error"]:
            IDLE_JOB["error"] = "generator failed: " + " | ".join(tail[-3:])
        log.info("idle video job for %s: %s", cid, IDLE_JOB)
        TRACE("IDLE-VIDEO", f"job finished for {cid}", job=dict(IDLE_JOB))
    except Exception as e:
        IDLE_JOB["error"] = str(e)
    finally:
        IDLE_JOB.update(running=False, stage=IDLE_JOB["stage"] if IDLE_JOB["error"] else "done")
        await restore_gpu()
        asyncio.create_task(restart_lipsync_after_job())


@app.post("/api/idle/generate")
async def idle_generate(body: dict):
    if IDLE_JOB["running"]:
        return JSONResponse({"error": "already making a video"}, 409)
    if not VIDEO_PY.exists():
        return JSONResponse({"error": "the video studio isn't installed (.venv-video missing)"}, 400)
    photo = A.chars.avatar_path(A.char_id)
    if photo is None or photo.suffix.lower() == ".svg":
        return JSONResponse({"error": "upload a photo of this friend first"}, 400)
    try:
        s = save_idle_settings(body)
    except ValueError as e:
        return JSONResponse({"error": f"check the video settings: {e}"}, 400)
    asyncio.create_task(run_idle_job(A.char_id, photo, s))
    return {"ok": True}


# ---- MeYouTalk: making a friend's mouth pack (Settings > Lip-sync, when MeYouTalk has none for their idle video) ----
MEYOU_JOB = {"running": False, "stage": "", "pct": 0, "error": None, "done": False, "seconds": None}
MEYOU_MODEL_GB = {"fast": 17.0, "best": 33.1}      # Turbo GGUF + FP8 text encoder + VAE / the whole Qwen-Image-2.1


def meyou_root():
    return meyoutalk.engine_root(ROOT, meyou_settings()["root"])


def meyou_model(root=None):
    root = root or meyou_root()
    return root / "image_creator" / "models" / "Qwen-Image-2.1" if root else None


def meyou_model_ready(root=None):
    """Fast (a Turbo GGUF and a text encoder: unsloth's FP8 file or the base model's own) or Best (the whole
    Qwen-Image-2.1), each with Qwen-Image-2.1's VAE, processor and configs."""
    m = meyou_model(root)
    if not (m and (m / "provenance.json").is_file() and (m / "model_index.json").is_file()):
        return False
    encoder = any((m / "text_encoder").glob("*.safetensors")) or \
        (m.parent / "Qwen-Image-2.1-text_encoder-FP8" / "Qwen-Image-2.1-text_encoder-FP8.safetensors").is_file()
    turbo = any((m.parent / "Qwen-Image-2.1-Turbo-GGUF").glob("*.gguf"))
    return encoder and (turbo or any((m / "transformer").glob("*.safetensors")))


@app.get("/api/meyou/status")
def meyou_status():
    import psutil
    root = meyou_root()
    video = A.chars.idle_path(A.char_id) if A.char_id else None
    pack = meyoutalk.find_pack(root, A.chars.folder(A.char_id), video) if (root and video) else None
    own = A.chars.folder(A.char_id) / "lipsync-library" if A.char_id else None
    packs = meyou_packs(root) if A.char_id else []
    using = Path(pack["library"]).resolve() if pack else None
    for p_ in packs:
        p_["current"] = using is not None and Path(p_["library"]).resolve() == using
        p_.pop("library"), p_.pop("calibration")
    return {"engine": bool(root) and meyoutalk.installed(root), "model_ready": meyou_model_ready(root),
            "packs": packs, "other_video": bool(not pack and own and (own / "avatar-calibration.json").exists()),
            "other_corners": meyoutalk.pack_corners(own / "avatar-calibration.json") if not pack and own else None,
            "other_size": meyoutalk.pack_size(own / "avatar-calibration.json") if not pack and own else 1.0,
            "model_gb": MEYOU_MODEL_GB,
            "video": video.name if video else None, "pack": (pack or {}).get("name"),
            "corners": meyoutalk.pack_corners(pack["calibration"]) if pack else None,
            "size": meyoutalk.pack_size(pack["calibration"]) if pack else 1.0,
            "own_pack": bool(own and (own / "images" / "manifest.json").exists()),
            "own_videos": meyoutalk.own_videos(A.chars.folder(A.char_id)) if A.char_id else None,
            "videos_folder": str(Path("characters", A.char_id, meyoutalk.VIDEO_FOLDER)) if A.char_id else None,
            "sheet": bool(own and (own / "mouths.png").exists()), "job": MEYOU_JOB,
            "ram_gb": round(psutil.virtual_memory().total / 2**30),
            "free_gb": round(shutil.disk_usage(root or ROOT).free / 1e9) if (root or ROOT).exists() else None}


@app.get("/api/meyou/frame")
def meyou_frame():
    """The idle video's first frame (the mouth pack is made from it)."""
    import cv2
    video = A.chars.idle_path(A.char_id) if A.char_id else None
    if video is None:
        return JSONResponse({"error": "no idle video"}, 400)
    cap = cv2.VideoCapture(str(video))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        return JSONResponse({"error": "couldn't read the idle video"}, 400)
    ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return Response(jpg.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store",
                    "X-Frame-Size": f"{frame.shape[1]}x{frame.shape[0]}"})


@app.get("/api/meyou/sheet")
def meyou_sheet():
    f = A.chars.folder(A.char_id) / "lipsync-library" / "mouths.png" if A.char_id else None
    if not f or not f.exists():
        return JSONResponse({"error": "no mouth pack yet"}, 404)
    return FileResponse(f, headers={"Cache-Control": "no-store"})


async def meyou_run(args, cwd):
    """Run the creator (FriendAlly's own Python) and follow its JSON progress lines; returns its last event."""
    proc = await asyncio.create_subprocess_exec(sys.executable, "-u", *args, cwd=str(cwd),
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    last, tail = {}, []
    async for raw in proc.stdout:
        line = raw.decode("utf-8", "replace").strip()
        try:
            msg = json.loads(line)
        except ValueError:
            tail = (tail + [line])[-8:]
            continue
        if not isinstance(msg, dict):
            continue
        last = msg
        if "progress" in msg:
            MEYOU_JOB.update(stage=msg.get("stage", ""), pct=msg["progress"])
    await proc.wait()
    if proc.returncode and not last.get("error"):
        last = {"error": "the mouth-pack maker stopped: " + " | ".join(tail[-3:])}
    return last


@app.post("/api/meyou/detect")
async def meyou_detect():
    """Where the lip corners are in the idle video's first frame (a face-landmark detector, checked for sense)."""
    root, video = meyou_root(), A.chars.idle_path(A.char_id) if A.char_id else None
    if not root or video is None:
        return JSONResponse({"error": "MeYouTalk or the idle video is missing"}, 400)
    out = await meyou_run([str(root / "image_creator" / "create_pack.py"), "--video", str(video), "--detect"], root)
    return out.get("detected") or {"ok": False, "why": out.get("error", "detection failed")}


async def meyou_job(cid, video, root, body):
    started = time.monotonic()
    folder = A.chars.folder(cid)
    new = folder / "lipsync-library.new"
    MEYOU_JOB.update(running=True, stage="Getting ready", pct=0, error=None, done=False, seconds=None)
    shutil.rmtree(new, ignore_errors=True)
    try:
        if not meyou_model_ready(root):                 # the licence was agreed to in Settings, for this download
            kind = "best" if body.get("model") == "best" else "fast"
            gb = MEYOU_MODEL_GB[kind]
            MEYOU_JOB.update(stage=f"Downloading the mouth-shape model ({kind.title()}, about {gb:.0f} GB, once)")
            target = meyou_model(root).parent            # the base, Turbo GGUF and FP8 text encoder folders
            have0 = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) if target.exists() else 0
            dl = asyncio.create_task(meyou_run([str(root / "image_creator" / "download_models.py")] +
                                               (["--best"] if kind == "best" else []), root))
            while not dl.done():
                await asyncio.sleep(3)
                have = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) if target.exists() else 0
                MEYOU_JOB["stage"] = (f"Downloading the mouth-shape model ({kind.title()}): {(have - have0) / 1e9:.1f} of "
                                      f"about {gb:.0f} GB (once)")
            if not meyou_model_ready(root):
                raise RuntimeError("the mouth-shape model didn't download: " + str(dl.result().get("error", "")))
        MEYOU_JOB.update(stage="Freeing the graphics card", pct=1)
        await ORCH.quiet()
        await A.lipsync.stop()
        await free_gpu()
        c = body["corners"]
        args = [str(root / "image_creator" / "create_pack.py"), "--video", str(video), "--out", str(new),
                "--corners", ",".join(str(round(float(v), 1)) for v in (c[0][0], c[0][1], c[1][0], c[1][1])),
                "--style", body.get("style", "photo"), "--subject", body.get("subject", "person")]
        if body.get("transitions", True):
            args.append("--transitions")
        result = await meyou_run(args, root)
        if result.get("error"):
            raise RuntimeError(result["error"])
        MEYOU_JOB.update(stage="Putting the new mouth pack in place", pct=99)
        await meyou_install_pack(folder, new, body)
        MEYOU_JOB.update(done=True, stage="Ready", pct=100)
        TRACE("MEYOUTALK", f"mouth pack made for {cid}", seconds=round(time.monotonic() - started))
    except Exception as e:
        MEYOU_JOB["error"] = str(e)
        log.warning("mouth pack for %s failed: %s", cid, e)
    finally:
        MEYOU_JOB.update(running=False, seconds=round(time.monotonic() - started))
        await restore_gpu()
        asyncio.create_task(restart_lipsync_after_job())


VIDEO_KEYS = ("video_to_reference", "video_crop")       # how the pack's mouth videos sit on its canvas


async def meyou_install_pack(folder, new, body):
    """The finished pack (lipsync-library.new) becomes the friend's lipsync-library; the previous one is kept beside
    it as lipsync-library.old-<time>. The made pack has only pictures, so the previous pack's mouth videos (and how
    they sit on the canvas) come along, and the Mouth size it was made at is remembered. Windows refuses to rename
    a folder something has open (a File Explorer window in it, a virus scan): it's tried for a while, then the
    files are moved one by one. If even that fails the new pack is kept (lipsync-library.made-<time>), never lost."""
    own = folder / "lipsync-library"
    stamp = time.strftime('%Y%m%d-%H%M%S')
    if own.exists() and body.get("keep_videos", True):   # not for a pack taken from someone else
        videos = meyoutalk.video_folder(own)
        if videos and not meyoutalk.video_folder(new):
            shutil.copytree(videos, new / meyoutalk.VIDEO_FOLDER)
            old_cal = json.loads((own / "avatar-calibration.json").read_text(encoding="utf-8-sig"))
            cal_path = new / "avatar-calibration.json"
            cal = json.loads(cal_path.read_text(encoding="utf-8-sig"))
            cal.update({k: old_cal[k] for k in VIDEO_KEYS if k in old_cal and k not in cal})
            cal_path.write_text(json.dumps(cal, indent=2), encoding="utf-8")
    try:
        size = min(max(float(body.get("size", 1.0)), 0.6), 1.6)
    except (TypeError, ValueError):
        size = 1.0
    cal_path = new / "avatar-calibration.json"
    cal = json.loads(cal_path.read_text(encoding="utf-8-sig"))
    cal["mouth_size"] = round(size, 3)
    cal_path.write_text(json.dumps(cal, indent=2), encoding="utf-8")

    async def rename(src, dst, tries=15):
        for i in range(tries):
            try:
                src.rename(dst)
                return True
            except PermissionError:
                await asyncio.sleep(1 + i // 5)
        return False

    async def move_contents(src, dst):                 # one item at a time (works when only a folder is held)
        dst.mkdir(exist_ok=True)
        moved = []
        for item in list(src.iterdir()):
            if not await rename(item, dst / item.name, tries=5):
                for name in reversed(moved):         # all or nothing: never leave a pack half-moved
                    await rename(dst / name, src / name)
                if not any(dst.iterdir()):
                    dst.rmdir()
                return False
            moved.append(item.name)
        return True

    if own.exists():
        old = folder / f"lipsync-library.old-{stamp}"
        if not await rename(own, old) and not await move_contents(own, old):
            kept = folder / f"lipsync-library.made-{stamp}"
            await rename(new, kept)
            raise RuntimeError(f"Windows wouldn't let FriendAlly move the old mouth pack out of the way (something "
                               f"has it open: close any File Explorer window showing it, then try again). The new "
                               f"pack is safe in {kept.name}.")
    if not await rename(new, own) and not await move_contents(new, own):
        raise RuntimeError(f"Windows wouldn't let FriendAlly put the new mouth pack in place (something has it "
                           f"open). It's in {new.name}: close any File Explorer window showing it and try again.")
    if new.exists():
        shutil.rmtree(new, ignore_errors=True)        # emptied by move_contents


def meyou_packs(root=None):
    """Every mouth pack on this computer (each friend's own, then MeYouTalk's), the active friend's first."""
    friends = sorted(((f["id"], f["name"], A.chars.folder(f["id"])) for f in A.chars.listing(A.char_id)),
                     key=lambda f: f[0] != A.char_id)
    out = meyoutalk.all_packs(root or meyou_root(), friends)
    vids = meyoutalk.own_videos(A.chars.folder(A.char_id)) if A.char_id else None
    if vids:                                         # their own mouth videos, not a pack yet
        out.insert(0, {"id": f"videos:{A.char_id}", "owner": "", "kind": "video", "qualities": ["standard", "transitions", "video"],
                       "library": str(A.chars.folder(A.char_id) / meyoutalk.VIDEO_FOLDER), "calibration": "",
                       "videos": vids})
    for p_ in out:
        if p_["id"].startswith("videos:"):
            p_["own"], p_["name"] = False, f"Their own mouth videos ({p_['videos']['count']} of 37)"
            continue
        p_["own"] = p_["id"] == f"friend:{A.char_id}"
        p_["name"] = ("Their own mouth pack" if p_["own"] else f"{p_['owner']}'s mouth pack"
                      if p_["id"].startswith("friend:") else f"MeYouTalk's {p_['owner']}")
    return out


@app.post("/api/meyou/place")
async def meyou_place(body: dict):
    """Move / resize the friend's mouth pack: re-place it at these lip corners ({corners: [[x, y], [x, y]]}) without
    remaking its shapes. A pack that came with MeYouTalk is copied into the friend's folder first."""
    out = await meyou_place_pack(body)
    if out.get("error"):
        return JSONResponse({"error": out["error"]}, out.get("status", 400))
    asyncio.create_task(load_lips())
    return out


async def meyou_place_pack(body):
    """Re-place the friend's pack at body["corners"] (already at body["size"], the Mouth size slider, which is kept
    in the calibration so Settings shows it again). {"ok", "corners", "size"} or {"error", "status"}; doesn't reload."""
    if MEYOU_JOB["running"]:
        return {"error": "a mouth pack is being made", "status": 409}
    root, video = meyou_root(), A.chars.idle_path(A.char_id) if A.char_id else None
    if not root or video is None:
        return {"error": "MeYouTalk or the idle video is missing"}
    own = A.chars.folder(A.char_id) / "lipsync-library"
    pack = meyoutalk.find_pack(root, A.chars.folder(A.char_id), video)
    source = body.get("source") or ""
    from_videos = source == f"videos:{A.char_id}"
    if from_videos:                                  # their own mouth videos: made into a pack below
        if not meyoutalk.own_videos(A.chars.folder(A.char_id)):
            return {"error": "there are no mouth videos in their MeYouTalk Video folder any more"}
    elif source and source != f"friend:{A.char_id}":  # another friend's pack, or one that comes with MeYouTalk
        pack = next((p_ for p_ in meyou_packs(root) if p_["id"] == source), None)
        if not pack:
            return {"error": "that mouth pack isn't there any more"}
    elif not pack or source:                         # their own pack (placed on another idle video until now)
        info = meyoutalk.pack_info(own, own / "avatar-calibration.json")
        if not info:
            return {"error": "this friend has no mouth pack yet: make one first"}
        pack = pack if pack and Path(pack["library"]).resolve() == own.resolve() else info
    try:
        c = body["corners"]
        if not (len(c) == 2 and all(len(p) == 2 for p in c) and float(c[1][0]) - float(c[0][0]) > 5):
            raise ValueError
    except Exception:
        return {"error": "set the two lip corners (red on the left, blue on the right)"}
    try:
        size = min(max(float(body.get("size", 1.0)), 0.6), 1.6)
    except (TypeError, ValueError):
        size = 1.0
    tmp = None
    if from_videos:                                  # the pictures from the videos, then placed at the dots below
        inbox = A.chars.folder(A.char_id) / meyoutalk.VIDEO_FOLDER
        tmp = A.chars.folder(A.char_id) / "lipsync-library.new"
        shutil.rmtree(tmp, ignore_errors=True)
        made = await meyou_run([str(root / "image_creator" / "make_video_pack.py"), "--idle", str(video),
                                "--videos", str(inbox), "--out", str(tmp), "--name", A.char_id], root)
        if made.get("error"):
            shutil.rmtree(tmp, ignore_errors=True)
            return {"error": made["error"]}
        shutil.copy2(tmp / "avatar-calibration.json", tmp / "avatar-calibration.source.json")
        lib, base = tmp, tmp / "avatar-calibration.source.json"
    else:
        lib, base = Path(pack["library"]), Path(pack["calibration"])
    if from_videos:
        out_dir = tmp
    elif lib.resolve() != own.resolve():             # someone else's pack: this friend gets their own copy
        tmp = A.chars.folder(A.char_id) / "lipsync-library.new"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(lib / "images" if (lib / "images").is_dir() else lib, tmp / "images",
                        ignore=shutil.ignore_patterns(meyoutalk.VIDEO_FOLDER))
        if (lib / "mouths.png").exists():
            shutil.copy2(lib / "mouths.png", tmp / "mouths.png")
        if meyoutalk.video_folder(lib):
            shutil.copytree(meyoutalk.video_folder(lib), tmp / meyoutalk.VIDEO_FOLDER)
        shutil.copy2(base, tmp / "avatar-calibration.source.json")
        base, out_dir = tmp / "avatar-calibration.source.json", tmp
    else:
        shutil.copy2(base, own / "avatar-calibration.previous.json")
        out_dir = own
    vsha = meyoutalk.video_hash(video)
    main = out_dir / "avatar-calibration.json"
    msha = json.loads(main.read_text(encoding="utf-8-sig")).get("video_sha256") if main.exists() else None
    if msha and msha != vsha:                        # keep its placement on the other idle video for switching back
        shutil.copy2(main, meyoutalk.side_calibration(out_dir, msha))
    out = await meyou_run([str(root / "image_creator" / "create_pack.py"), "--video", str(video), "--out", str(out_dir),
                           "--corners", ",".join(str(round(float(v), 1)) for v in (c[0][0], c[0][1], c[1][0], c[1][1])),
                           "--calibrate-only", "--base-calibration", str(base)], root)
    if out.get("error"):
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        return {"error": out["error"]}
    cal_path = out_dir / "avatar-calibration.json"
    cal = json.loads(cal_path.read_text(encoding="utf-8-sig"))
    cal["mouth_size"] = round(size, 3)
    cal_path.write_text(json.dumps(cal, indent=2), encoding="utf-8")
    meyoutalk.side_calibration(out_dir, vsha).unlink(missing_ok=True)   # the current one is avatar-calibration.json
    if from_videos:                                  # all 23 shapes from the recordings, lined up and colour-matched
        mids = await meyou_run([str(root / "image_creator" / "mids_from_videos.py"), "--pack", str(tmp), "--full"], root)
        if mids.get("error"):
            shutil.rmtree(tmp, ignore_errors=True)
            return {"error": mids["error"]}
    if tmp:
        (tmp / "avatar-calibration.source.json").unlink(missing_ok=True)
        try:                                         # their own earlier pack is kept beside it (old-<time>)
            await meyou_install_pack(A.chars.folder(A.char_id), tmp, {"size": size, "keep_videos": False})
        except Exception as e:
            return {"error": str(e)}
        mlook = video.with_name(video.stem + ".meyoutalk.look.json")
        if not mlook.exists() and not from_videos:   # another face: a big blend would bring their nose and cheeks
            mlook.write_text(json.dumps({**MEYOU_LOOK_DEFAULTS, "area": "auto"}, indent=1), encoding="utf-8")
        if from_videos:                              # the videos are in the pack now: moved, not copied
            from_dir = A.chars.folder(A.char_id) / meyoutalk.VIDEO_FOLDER
            for f in from_dir.glob("*.mp4"):
                if (own / meyoutalk.VIDEO_FOLDER / f.name).is_file():
                    f.unlink(missing_ok=True)
            try:
                from_dir.rmdir()                     # only if nothing else is in it
            except OSError:
                pass
    cal_path = own / "avatar-calibration.json"
    TRACE("MEYOUTALK", f"mouth re-placed for {A.char_id} at {c}, size {size:.2f}")
    return {"ok": True, "corners": meyoutalk.pack_corners(cal_path), "size": round(size, 3)}


@app.post("/api/meyou/videos/open")
def meyou_videos_open():
    """Make and show the friend's MeYouTalk Video folder (their own 37 mouth videos go in it)."""
    if not A.char_id:
        return JSONResponse({"error": "no friend"}, 400)
    d = A.chars.folder(A.char_id) / meyoutalk.VIDEO_FOLDER
    d.mkdir(exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(d))
    return {"ok": True, "folder": str(d)}


@app.post("/api/meyou/face")
def meyou_face(body: dict):
    """The idle video's first frame cropped to the base mouth videos' framing (512 x 512, the lips' corners where the
    base set has them: centre 257, 248, 154 px apart, level), saved as <friend>/mouth-video-face.png: the picture
    to make their own mouth videos from."""
    import cv2
    import numpy as np
    video = A.chars.idle_path(A.char_id) if A.char_id else None
    try:
        (x0, y0), (x1, y1) = [(float(p[0]), float(p[1])) for p in body["corners"]]
        if x1 - x0 < 6:
            raise ValueError
    except Exception:
        return JSONResponse({"error": "set the two lip corners (red on the left, blue on the right)"}, 400)
    if video is None:
        return JSONResponse({"error": "no idle video"}, 400)
    cap = cv2.VideoCapture(str(video))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        return JSONResponse({"error": "couldn't read the idle video"}, 400)
    s = 154.0 / float(np.hypot(x1 - x0, y1 - y0))                 # the base set: lips 154 px wide, centre (257, 248)
    a = -np.arctan2(y1 - y0, x1 - x0)                              # and level
    c, n = s * np.cos(a), s * np.sin(a)
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    m = np.array([[c, -n, 257 - (c * mx - n * my)], [n, c, 248 - (n * mx + c * my)]])
    face = cv2.warpAffine(frame, m, (512, 512), flags=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA,
                          borderMode=cv2.BORDER_REPLICATE)
    out = A.chars.folder(A.char_id) / "mouth-video-face.png"
    cv2.imwrite(str(out), face)
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(out)])
    return {"ok": True, "file": str(out), "scale": round(s, 3)}


@app.post("/api/meyou/make")
async def meyou_make(body: dict):
    """Make this friend's mouth pack: {corners: [[x, y], [x, y]], style, subject, transitions, licence_agreed}."""
    if MEYOU_JOB["running"] or IDLE_JOB["running"]:
        return JSONResponse({"error": "the graphics card is busy making something else"}, 409)
    root, video = meyou_root(), A.chars.idle_path(A.char_id) if A.char_id else None
    if not root or not meyoutalk.installed(root) or video is None:
        return JSONResponse({"error": "MeYouTalk or the idle video is missing"}, 400)
    if not meyou_model_ready(root) and not body.get("licence_agreed"):
        return JSONResponse({"error": "agree to the mouth-shape model's licence first"}, 400)
    try:
        c = body["corners"]
        if not (len(c) == 2 and all(len(p) == 2 for p in c) and float(c[1][0]) - float(c[0][0]) > 5):
            raise ValueError
    except Exception:
        return JSONResponse({"error": "set the two lip corners (left, then right)"}, 400)
    if body.get("licence_agreed"):
        TRACE("MEYOUTALK", "the user agreed to the mouth-shape models' licences for the " +
              ("Best (Qwen-Image-2.1)" if body.get("model") == "best" else
               "Fast (Qwen-Image-2.1-Turbo, unsloth GGUF and FP8, Qwen-Image-2.1)") + " download")
    asyncio.create_task(meyou_job(A.char_id, video, root, body))
    return {"ok": True}


def save_idle_settings(body):
    """The studio form, remembered per friend (so a prompt you're working on survives closing the page)."""
    s = idle_settings(A.cfg)
    for k in list(IDLE_DEFAULTS) + ["seed"]:        # what the form sent wins, and is remembered for Redo
        v = body.get(k)
        if k == "seed" and k in body:
            s["seed"] = int(v) if str(v).strip().lstrip("-").isdigit() else "random"
        elif v not in (None, ""):
            s[k] = v if k in ("prompt", "negative") else float(v) if k in ("seconds", "cfg") else int(float(v))
    s["prompt"], s["negative"] = str(s["prompt"]).strip(), str(s["negative"]).strip()
    over = A.chars.overrides(A.char_id)
    over.setdefault("character", {})["idle"] = s
    over["character"].pop("idle_prompt", None)
    A.chars.save_overrides(A.char_id, over)
    A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    return s


@app.post("/api/idle/settings")
async def idle_save_settings(body: dict):
    try:
        save_idle_settings(body)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, 400)
    return {"ok": True}


@app.get("/api/idle/settings")
def idle_get_settings():
    return {"settings": idle_settings(A.cfg), "defaults": IDLE_DEFAULTS}


@app.get("/api/idle/status")
def idle_status():
    f = A.chars.folder(A.char_id)
    return {**IDLE_JOB, "has_candidate": (f / "idle_candidate.mp4").exists(),
            "has_idle": A.chars.idle_path(A.char_id) is not None,
            "idle_key": f"{A.char_id}/{(A.chars.idle_path(A.char_id) or Path('')).name}",
            "lips_preparing": A.lipsync.preparing, "lips_ready": A.lipsync.ready,
            "lips_enabled": bool(A.cfg.get("lipsync", {}).get("enabled", True)),
            "lips_running": A.lipsync.ws is not None, "lips_error": A.lipsync.error,
            "lips_engine": A.lipsync.engine, "lips_note": getattr(A.lipsync, "note", "")}


@app.get("/idle_candidate")
def idle_candidate():
    p = A.chars.folder(A.char_id) / "idle_candidate.mp4"
    if not p.exists():
        return JSONResponse({"error": "no candidate"}, 404)
    return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.post("/api/idle/keep")
async def idle_keep():
    f = A.chars.folder(A.char_id)
    if not (f / "idle_candidate.mp4").exists():
        return JSONResponse({"error": "nothing to keep"}, 400)
    dest = A.chars.unique_idle_name(A.char_id, f"made_{datetime.now():%Y-%m-%d_%H%M}")
    os.replace(f / "idle_candidate.mp4", dest)          # earlier videos stay in the library
    await use_idle(dest)
    return {"ok": True, "file": dest.name}


async def use_idle(path):
    prev = A.chars.idle_path(A.char_id)
    src = look_file(prev) if prev is not None and look_file(prev).exists() else None
    if src is None:                                    # the photo was in use: this friend's latest look
        looks = sorted(A.chars.idle_dir(A.char_id).glob("*.look.json"), key=lambda f: f.stat().st_mtime)
        src = looks[-1] if looks else None
    if path is not None and src is not None and not look_file(Path(path)).exists() and src != look_file(Path(path)):
        # a video with no mouth look of its own starts with the one in use (not FriendAlly's default), so
        # trying several idle videos keeps your settings; each video keeps its own from then on
        shutil.copy2(src, look_file(Path(path)))
        log.info("%s starts with the mouth look of %s", Path(path).name, src.name)
    A.chars.set_idle(A.char_id, path)
    A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    asyncio.create_task(load_lips())                     # prepares the face once per video (cached)
    await ORCH.send({"type": "reload"})


PROBE_CACHE, PROBE_LOCK = {}, threading.Lock()


def probe_video(path):
    """(seconds, width, height, fps) via PyAV; raises if it can't be decoded. One at a time (PyAV/FFmpeg in
    several threads at once is a crash risk) and remembered per file, so Settings doesn't re-read the library."""
    p = Path(path)
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime)
    with PROBE_LOCK:
        if key not in PROBE_CACHE:
            PROBE_CACHE[key] = _probe(p)
        return PROBE_CACHE[key]


def _probe(path):
    import av
    with av.open(str(path)) as box:
        v = box.streams.video[0]
        frame = next(box.decode(video=0))                  # proves the browser-style decode works
        fps = float(v.average_rate or 24)
        secs = float(v.duration * v.time_base) if v.duration else float(box.duration or 0) / 1e6
        return round(secs, 1), frame.width, frame.height, round(fps, 2)


# ---- mouth look: per-video grading / blend settings (avatar_studio/mouth_look.py), live preview -----------
# MeYouTalk's own look (its engine's defaults), tuned by hand for Sue's videos and pictures, without her placement
# (blend offset, mouth dx / dy): no zone (it uses its calibration), neutral colour, a big soft oval that reaches
# the jaw and cheeks (Video quality's whole-face videos blend in there; pictures are limited to their own crop).
# Its dissolve (MeYouTalk's mouth_library.frame_dissolve): a new mouth fades in over its own length in frames, up
# to dissolve_frames, with dissolve_ghost of the previous mouth left on the last fade frame.
MEYOU_LOOK_DEFAULTS = {**MOUTH_LOOK_DEFAULTS, "zone": None, "mouth_size": 1.0, "brightness": 0.0, "contrast": 1.0,
                       "saturation": 1.0, "sharpen": 0.0, "opacity": 1.0, "area": "custom",
                       "size_x": 0.75, "size_y": 0.6, "falloff_x": 0.2, "falloff_y": 0.15, "offset_x": 0.0,
                       "offset_y": 0.0, "roundness": 0.8, "mouth_dx": 0.0, "mouth_dy": 0.0, "keep_in_face": True,
                       "dissolve_frames": 3, "dissolve_ghost": 0.1,
                       # Video quality (MeYouTalk's video_mouths): the crossfade where two sounds meet on their
                       # neutral-facing sides, and the up/down motion blur of the lower mouth on quick movements.
                       "video_fade_frames": 2, "motion_blur": True, "blur_strength": 15.0, "blur_frame_cap": 2,
                       "blur_y": 0.47, "blur_feather": 0.2}
MEYOU_LOOK_RANGES = {**MOUTH_LOOK_RANGES, "dissolve_frames": (0, 8), "dissolve_ghost": (0.0, 0.9),
                     "video_fade_frames": (0, 6), "blur_strength": (0.0, 32.0), "blur_frame_cap": (1, 6),
                     "blur_y": (0.0, 1.0), "blur_feather": (0.0, 0.5)}


def meyou_now():
    return A.lipsync.engine == "meyoutalk"


def look_defaults():
    return MEYOU_LOOK_DEFAULTS if meyou_now() else MOUTH_LOOK_DEFAULTS


def look_file(video):
    """Each engine keeps its own look for a video (MuseTalk's zone / size mean nothing to MeYouTalk)."""
    return video.with_name(video.stem + (".meyoutalk" if meyou_now() else "") + ".look.json")


def look_default_file(video):
    """The video's own defaults (what its "Default ..." buttons go back to), e.g. shipped with a friend."""
    return video.with_name(video.stem + (".meyoutalk" if meyou_now() else "") + ".look.default.json")


def video_defaults(video):
    try:
        return {**look_defaults(), **json.loads(look_default_file(video).read_text(encoding="utf-8"))}
    except Exception:
        return dict(look_defaults())


def shipped_lipsync_defaults():
    """Lip-sync > Advanced as shipped (config.default.yaml): for "Default advanced settings"."""
    try:
        d = (yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8")) or {}).get("lipsync") or {}
    except Exception:
        d = {}
    return {"batch": int(d.get("batch", 8)), "advanced": dict(d.get("advanced") or {})}


def read_look(video):
    if video is None or not look_file(video).exists():
        return {}
    try:
        return json.loads(look_file(video).read_text(encoding="utf-8"))
    except Exception:
        return {}


@app.get("/api/lips/look")
def lips_look():
    video = A.chars.idle_path(A.char_id)
    info = A.lipsync.info or {}
    mcfg, pack = meyou_settings(), A.lipsync.pack
    engine = {"wanted": A.cfg.get("lipsync", {}).get("engine", "musetalk"), "using": A.lipsync.engine,
              "note": getattr(A.lipsync, "note", ""), "quality": mcfg["quality"],
              "qualities": (pack or {}).get("qualities", ["standard", "transitions"]),
              "pack": (pack or {}).get("name"), "running_quality": info.get("quality"),
              "product": info.get("product"), "version": info.get("version")}
    return {"video": video.name if video else None, "look": {**look_defaults(), **read_look(video)},
            "engine": engine, "geometry": not meyou_now(), "offset_ms": A.lipsync.offset_ms,
            "defaults": look_defaults(), "ranges": MEYOU_LOOK_RANGES, "frames": info.get("frames"),
            "ready": A.lipsync.ready, "preparing": A.lipsync.preparing, "stylised": info.get("stylised", False),
            "enabled": A.cfg.get("lipsync", {}).get("enabled", True), "updating": LIP_JOB["busy"],
            "stage": LIP_JOB["stage"], "error": LIP_JOB["error"],
            "video_defaults": video_defaults(video) if video else MOUTH_LOOK_DEFAULTS,
            "advanced_defaults": shipped_lipsync_defaults()}


def lip_slot_file(n):
    return A.chars.folder(A.char_id) / "lip_saves" / f"slot{int(n)}.json"


@app.get("/api/lips/slots")
def lips_slots():
    """Lip-sync > Saved versions: 1-9 hold a mouth look + the Advanced settings, named; 0 is the default."""
    out = [{"n": 0, "name": "Default (this video as it arrived, Advanced as shipped)", "saved": "", "used": True}]
    for n in range(1, 10):
        f = lip_slot_file(n)
        try:
            d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        except Exception:
            d = None
        out.append({"n": n, "name": (d or {}).get("name", ""), "saved": (d or {}).get("saved", ""), "used": d is not None})
    return {"slots": out}


@app.get("/api/lips/slot/{n}")
def lips_slot(n: int):
    """What a slot holds (Settings fills the section with it; "Update lip-sync" applies it)."""
    if n == 0:
        video = A.chars.idle_path(A.char_id)
        d = shipped_lipsync_defaults()
        return {"look": video_defaults(video) if video else dict(MOUTH_LOOK_DEFAULTS),
                "lipsync": {"batch": d["batch"], "advanced": d["advanced"]}}
    f = lip_slot_file(n)
    if not f.exists():
        return JSONResponse({"error": "that slot is empty"}, 404)
    return json.loads(f.read_text(encoding="utf-8"))


@app.post("/api/lips/slot")
def lips_slot_save(body: dict):
    n = int(body.get("n", 0))
    if not 1 <= n <= 9:
        return JSONResponse({"error": "choose a slot from 1 to 9 (the default can't be saved over)"}, 400)
    f = lip_slot_file(n)
    f.parent.mkdir(exist_ok=True)
    lips = body.get("lipsync") or {}
    f.write_text(json.dumps({"name": " ".join(str(body.get("name") or f"Slot {n}").split())[:40],
                             "saved": time.strftime("%Y-%m-%d %H:%M"), "look": body.get("look") or {},
                             "lipsync": {k: lips[k] for k in ("fps", "batch", "advanced") if k in lips}},
                            indent=1), encoding="utf-8")
    return lips_slots()


LIP_JOB = {"busy": False, "stage": "", "error": ""}


async def restart_lipsync_now():
    """Stop the lip-sync worker and start it again with the current settings (then prepare this video)."""
    lcfg = A.cfg.get("lipsync", {})
    A.lipsync.decoder = lcfg.get("decoder", "fast")
    A.lipsync.lip_fps = float(lcfg.get("fps", 0) or 0)
    A.lipsync.batch = int(lcfg.get("batch", 8))
    A.lipsync.options = dict(lcfg.get("advanced") or {})
    await A.lipsync.stop()
    if lcfg.get("enabled", True):
        if not await A.lipsync.start():
            if not A.lipsync.installed():
                raise RuntimeError("MeYouTalk isn't installed" if A.lipsync.engine == "meyoutalk" else
                                   "MuseTalk isn't installed on this computer (its models or .venv-video are "
                                   "missing: run setup.bat)")
            raise RuntimeError("the lip-sync could not start (see the log)")
        LIP_JOB["stage"] = "preparing"
        await load_lips()


async def restart_lipsync_after_job():
    """After a job that stopped the lip-sync (a mouth pack, an idle video): a full restart, which chooses the engine
    again (a new mouth pack means MeYouTalk), marked as an update so nothing else restarts it meanwhile."""
    if LIP_JOB["busy"]:
        return
    LIP_JOB.update(busy=True, error="", stage="restarting")
    try:
        await restart_lipsync_now()
    except Exception as e:
        log.warning("lip-sync restart after the job failed: %s", e)
        LIP_JOB["error"] = str(e)
    finally:
        LIP_JOB.update(busy=False, stage="")


async def lipsync_watchdog():
    """Keep the lip-sync alive. If it should be running but hasn't been ready for 2 minutes (the worker died, the
    connection gave up), or the computer has just woken up (sleep can reset the graphics card), restart it."""
    last, bad_since = time.time(), None
    while True:
        await asyncio.sleep(5)
        now = time.time()
        woke = now - last > 30                     # this loop wakes every 5 s: a big gap = the computer slept
        last = now
        want = (A.char_id is not None and A.cfg.get("lipsync", {}).get("enabled", True) and A.lipsync.installed()
                and A.chars.idle_path(A.char_id) is not None)
        if not want or LIP_JOB["busy"] or MEYOU_JOB["running"] or IDLE_JOB["running"]:
            bad_since = None                       # stopped on purpose: a mouth pack or idle video is being made
            continue
        healthy = A.lipsync.ready or A.lipsync.preparing is not None
        bad_since = None if healthy else (bad_since or now)
        died = A.lipsync.proc is not None and A.lipsync.proc.returncode is not None and not A.lipsync.stopping
        if woke or died or (bad_since and now - bad_since > 120):
            why = ("the computer woke from sleep" if woke else "the lip-sync worker stopped" if died
                   else "the lip-sync stopped responding")
            log.warning("%s: restarting the lip-sync", why)
            TRACE("LIPSYNC", f"watchdog: {why}, restarting")
            LIP_JOB.update(busy=True, error="", stage="restarting")
            try:
                await restart_lipsync_now()
            except Exception as e:
                log.warning("watchdog restart failed: %s", e)
                LIP_JOB["error"] = str(e)
            finally:
                LIP_JOB.update(busy=False, stage="")
                bad_since = None
                last = time.time()
LIP_MODEL_KEYS = ("enabled", "decoder", "fps", "batch", "advanced", "engine", "meyoutalk")


@app.post("/api/lips/update")
async def lips_update(body: dict):
    """Settings > Lip-sync > "Update lip-sync": the whole section in one go - the model settings (quality, frame
    rate, Advanced), the timing and this video's mouth look. Exactly one thing happens: a restart (model settings
    changed; it prepares the video with the new look as it loads), a re-preparation (mouth position / size
    changed), or just the new colour / blend. Poll /api/lips/look until updating is false and the lips are ready."""
    if LIP_JOB["busy"]:
        return JSONResponse({"error": "the lip-sync is still updating; wait for it to finish"}, 409)
    placed = False
    chosen = (body.get("lipsync") or {}).get("engine", A.cfg.get("lipsync", {}).get("engine")) == "meyoutalk"
    if isinstance(body.get("meyou_place"), dict) and chosen:   # the dots / Mouth size changed, or a pack placed here
        out = await meyou_place_pack(body["meyou_place"])
        if out.get("error"):
            return JSONResponse({"error": "Moving the mouth didn't work: " + out["error"]}, out.get("status", 400))
        placed = True
    new = copy.deepcopy(body.get("lipsync") or {})
    lcfg = A.global_cfg.setdefault("lipsync", {})
    old = {k: copy.deepcopy(lcfg.get(k)) for k in LIP_MODEL_KEYS}
    if "offset_ms" in new:                           # the timing slider is for the engine this friend uses
        if meyou_now():
            new.setdefault("meyoutalk", {})["offset_ms"] = int(new.pop("offset_ms"))
        else:
            new["offset_ms"] = int(new["offset_ms"])
    if isinstance(new.get("meyoutalk"), dict):
        new["meyoutalk"] = {**(lcfg.get("meyoutalk") or {}), **new["meyoutalk"]}
    for k in LIP_MODEL_KEYS + ("offset_ms",):
        if k in new:
            lcfg[k] = copy.deepcopy(new[k])
    save_cfg(A.global_cfg)
    A.cfg["lipsync"] = copy.deepcopy(lcfg)
    def model(c):                                    # what needs a restart (MeYouTalk's timing doesn't)
        return {**c, "meyoutalk": {k: v for k, v in (c.get("meyoutalk") or {}).items() if k != "offset_ms"}}
    restart = any(model(old)[k] != model(lcfg).get(k) for k in LIP_MODEL_KEYS)
    if not restart:
        configure_lipsync()                          # the new timing
    video = A.chars.idle_path(A.char_id) if A.char_id else None
    look, prep = None, False
    if video is not None and isinstance(body.get("look"), dict):
        look = {k: v for k, v in body["look"].items() if k in look_defaults()}
        if meyou_now():                              # it uses its calibration: no zone, no mouth size
            look.update(zone=None, mouth_size=1.0)
        before = read_look(video)
        look_file(video).write_text(json.dumps(look, indent=1), encoding="utf-8")
        prep = not meyou_now() and any(before.get(k, MOUTH_LOOK_DEFAULTS[k]) != look.get(k, MOUTH_LOOK_DEFAULTS[k])
                                       for k in MOUTH_PREP_KEYS)
    prep = prep or placed                            # the moved mouth loads with the new calibration
    LIP_JOB.update(busy=True, error="", stage="restarting" if restart else "preparing" if prep else "applying")
    log.info("update lip-sync: %s", "restart with new settings" if restart else
             "re-prepare this video" if prep else "new colour / blend")

    async def run():
        try:
            if restart:
                await restart_lipsync_now()
            elif prep:
                await load_lips()
            elif look is not None:
                await A.lipsync.set_look(look)
        except Exception as e:
            log.warning("update lip-sync failed: %s", e)
            LIP_JOB["error"] = str(e)
        finally:
            LIP_JOB.update(busy=False, stage="")

    asyncio.create_task(run())
    return {"ok": True, "restart": restart, "preparing": prep, "placed": placed}


@app.post("/api/lips/look")
async def lips_save_look(body: dict):
    video = A.chars.idle_path(A.char_id)
    if video is None:
        return JSONResponse({"error": "no idle video in use"}, 400)
    look = {k: v for k, v in (body.get("look") or {}).items() if k in look_defaults()}
    if meyou_now():
        look.update(zone=None, mouth_size=1.0)
    old = read_look(video)
    look_file(video).write_text(json.dumps(look, indent=1), encoding="utf-8")
    if not meyou_now() and any(old.get(k, MOUTH_LOOK_DEFAULTS[k]) != look.get(k, MOUTH_LOOK_DEFAULTS[k])
                               for k in MOUTH_PREP_KEYS):
        asyncio.create_task(load_lips())                   # new mouth zone / size: the crop changes, re-prepare
        return {"ok": True, "preparing": True}
    await A.lipsync.set_look(look)
    return {"ok": True}


@app.get("/api/lips/frame")
async def lips_frame(frame: int = 0):
    """A plain idle-video frame + the detected face box, for marking the mouth zone."""
    try:
        return await A.lipsync.frame(frame)
    except Exception as e:
        return JSONResponse({"error": str(e)}, 400)


PREVIEW_PCM = {}


@app.post("/api/lips/preview")
async def lips_preview(body: dict):
    """A still of the generated mouth with the given settings (Settings > Mouth look)."""
    from fastapi.responses import Response
    loop = asyncio.get_running_loop()
    key = id(A.tts)
    if meyou_now():                                   # a held mouth shape: no voice sample (or graphics card) needed
        look = {**(body.get("look") or {}), "zone": None, "mouth_size": 1.0}
        try:
            jpg = await A.lipsync.preview(look, int(body.get("frame", 0)), bool(body.get("show_area")), 24000, b"")
        except Exception as e:
            return JSONResponse({"error": str(e)}, 400)
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    if key not in PREVIEW_PCM:                        # one sample sentence per voice, made once
        if A.tts is None:
            return JSONResponse({"error": "no voice loaded right now"}, 400)
        audio = await loop.run_in_executor(None, A.tts.synth, "Hello there! How are you doing today?")
        if audio is None or len(audio) < 2400:            # a voice still loading gives nothing: MuseTalk can't use it
            return JSONResponse({"error": "the voice isn't ready yet: try again in a moment"}, 400)
        PREVIEW_PCM.clear()
        PREVIEW_PCM[key] = (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()
    try:
        jpg = await A.lipsync.preview(body.get("look") or {}, int(body.get("frame", 0)),
                                      bool(body.get("show_area")), 24000, PREVIEW_PCM[key])
    except Exception as e:
        return JSONResponse({"error": str(e)}, 400)
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---- emotion clips: body language while the user talks (never while she thinks or speaks: lips need idle) ----
def clip_settings(cfg):
    ch = cfg["character"]
    return {"map": ch.get("emotion_videos") or {}, "sleep": ch.get("sleep_video") or "",
            "fade_ms": int(ch.get("emotion_fade_ms", 50)), "hold_s": float(ch.get("emotion_hold_s", 3)),
            "sound": bool(ch.get("emotion_sound", False)), "volume": float(ch.get("emotion_volume", 0.6)),
            "after_talk": bool(ch.get("emotion_after_talk", False)),
            "emotions": list(cfg["emotion"]["available"]), "intensities": list(cfg["emotion"].get("intensity", [])),
            "default": cfg["emotion"].get("default", "neutral")}


@app.get("/api/emotion_videos")
def emotion_videos():
    return {**clip_settings(A.cfg), "videos": [p.name for p in A.chars.idle_videos(A.char_id)]}


@app.post("/api/emotion_videos")
async def save_emotion_videos(body: dict):
    """The whole emotion setup at once (Settings > Emotions > Update emotions): the names (what the subconscious
    can feel), the strengths, the default emotion and the clip linked to each. Owned by this button only."""
    files = {p.name for p in A.chars.idle_videos(A.char_id)}
    names = []
    for n in body.get("emotions") or []:
        n = " ".join(str(n).lower().split())
        if n and n not in names:
            names.append(n)
    if not names:
        return JSONResponse({"error": "keep at least one emotion"}, 400)
    over = A.chars.overrides(A.char_id)
    ch = over.setdefault("character", {})
    # keys: "angry" (every strength) or "intensely angry" (just that strength: e.g. a rage clip)
    strengths = A.cfg["emotion"].get("intensity", [])
    if isinstance(body.get("strengths"), list):
        strengths = []
        for s in body["strengths"]:
            s = " ".join(str(s).lower().split())
            if s and " " not in s and s not in strengths and s not in names:
                strengths.append(s)

    def valid(key):
        first, _, rest = key.partition(" ")
        return key in names or (first in strengths and rest in names)
    asked = body.get("map") or {}
    ch["emotion_videos"] = {k: Path(str(v)).name for k, v in asked.items()
                            if valid(k) and v and Path(str(v)).name in files}
    dropped = sorted(k for k in asked if k not in ch["emotion_videos"])
    sleep = Path(str(body.get("sleep") or "")).name
    ch["sleep_video"] = sleep if sleep in files else ""
    ch["emotion_fade_ms"] = int(min(2000, max(0, float(body.get("fade_ms", 50)))))
    ch["emotion_hold_s"] = float(min(30, max(0, float(body.get("hold_s", 3)))))
    ch["emotion_sound"] = bool(body.get("sound", False))
    ch["emotion_volume"] = float(min(1, max(0, float(body.get("volume", 0.6)))))
    ch["emotion_after_talk"] = bool(body.get("after_talk", False))
    emo = over.setdefault("emotion", {})
    emo["available"] = names
    emo["intensity"] = list(strengths)
    default = " ".join(str(body.get("default") or A.cfg["emotion"].get("default", "")).lower().split())
    emo["default"] = default if default in names else "neutral" if "neutral" in names else names[0]
    A.chars.save_overrides(A.char_id, over)
    A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    sub = A.subconscious                             # a strength or emotion that's gone can't stay "current"
    if sub.emotion.get("emotion") not in names or (strengths and sub.emotion.get("intensity") not in strengths):
        sub.emotion = {"emotion": emo["default"], "intensity": strengths[0] if strengths else ""}
        A.state.set("emotion", sub.emotion)
    sub.reset_utterance()
    await ORCH.send({"type": "clips", **clip_settings(A.cfg)})       # the window picks them up at once
    return {"ok": True, "dropped": dropped}


@app.post("/api/idle/import_one")
async def idle_import_one(file: UploadFile = File(...), name: str = Form(""), slot: str = Form(""),
                          mode: str = Form("auto")):
    """Add a video to the friend's library under its own file name, for `slot` (an emotion, "idle", "sleeping"
    or ""). One name = one video: the same content is reused; a same-named video that nothing else uses (or
    only this slot) is replaced. A same-named, different video used elsewhere is a double-up: mode "auto"
    answers {conflict} so the window can ask; "rename" saves it as Name(1).mp4; "replace" overwrites it."""
    src = Path(file.filename or "video.mp4")
    if src.suffix.lower() != ".mp4":
        return JSONResponse({"error": f"{src.name}: use .mp4 videos"}, 400)
    lib = A.chars.idle_dir(A.char_id)
    stem = A.chars.clean_stem(name.strip() or src.stem)
    tmp = lib / f".{stem}.uploading"
    with open(tmp, "wb") as out:
        while chunk := await file.read(1 << 20):
            out.write(chunk)
    loop = asyncio.get_running_loop()
    try:
        secs, w, h, fps = await loop.run_in_executor(None, probe_video, tmp)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        return JSONResponse({"error": f"couldn't read {src.name}: {e}"}, 400)
    info = {"seconds": secs, "width": w, "height": h}
    existing = next((p for p in lib.glob("*.mp4") if p.name.lower() == f"{stem}.mp4".lower()), None)
    if existing is None:
        dest = lib / f"{stem}.mp4"
        os.replace(tmp, dest)
        return {"ok": True, "file": dest.name, **info}
    same = await loop.run_in_executor(None, lambda: file_digest(tmp) == file_digest(existing))
    if same:                                        # the very same video: just use it
        tmp.unlink(missing_ok=True)
        return {"ok": True, "file": existing.name, "reused": True, **info}
    slots = set(slot.split("|"))                   # what this video is for ("angry|sleeping")
    others = [u for u in video_uses().get(existing.name.lower(), []) if u not in slots]
    if not others or mode == "replace":            # a new version of the same video: replace it
        try:
            os.replace(tmp, existing)
        except OSError:
            tmp.unlink(missing_ok=True)
            return JSONResponse({"error": f"{existing.name} is busy (the lips may be preparing); try again in a "
                                          "moment"}, 409)
        name = existing.name
        if name != f"{stem}.mp4":                   # angry.mp4 replaced by Angry.mp4: take the new spelling
            os.replace(existing, lib / f"{stem}.mp4")
            if look_file(existing).exists():
                os.replace(look_file(existing), look_file(lib / f"{stem}.mp4"))
            name = f"{stem}.mp4"
        was_idle = relink_video(existing.name, name)
        if was_idle:
            asyncio.create_task(load_lips())        # the idle video changed: prepare its lips
        await ORCH.send({"type": "clips", **clip_settings(A.cfg)})
        return {"ok": True, "file": name, "replaced": True, **info}
    if mode == "rename":                           # a different video with the same name: Name(1).mp4
        dest = A.chars.unique_idle_name(A.char_id, stem)
        os.replace(tmp, dest)
        return {"ok": True, "file": dest.name, "renamed": True, **info}
    tmp.unlink(missing_ok=True)
    return {"conflict": True, "file": existing.name, "used_by": others,
            "suggestion": A.chars.unique_idle_name(A.char_id, stem).name}


def file_digest(p):
    import hashlib
    h = hashlib.sha1()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


@app.post("/api/idle/remove_unused")
async def idle_remove_unused():
    """Delete library videos that nothing uses (not the idle video, no emotion, not sleeping)."""
    uses = video_uses()
    removed, freed = [], 0
    for p in A.chars.idle_videos(A.char_id):
        if p.name.lower() in uses:
            continue
        freed += p.stat().st_size
        p.unlink()
        if look_file(p).exists():
            look_file(p).unlink()
        removed.append(p.name)
    for p in A.chars.idle_dir(A.char_id).glob("*.json"):          # mouth settings of videos that are gone
        stem = p.name.split(".look")[0]
        if ".look" in p.name and not p.with_name(stem + ".mp4").exists():
            p.unlink()
    PROBE_CACHE.clear()
    log.info("removed %d unused videos (%.0f MB): %s", len(removed), freed / 1e6, ", ".join(removed))
    return {"ok": True, "removed": removed, "mb": round(freed / 1e6)}


@app.get("/api/idle/videos")
def idle_videos():
    cur = A.chars.idle_path(A.char_id)
    uses = video_uses()
    out = []
    for p in A.chars.idle_videos(A.char_id):
        try:
            secs, w, h, fps = probe_video(p)
        except Exception:
            secs = w = h = fps = None
        out.append({"file": p.name, "seconds": secs, "width": w, "height": h, "fps": fps,
                    "mb": round(p.stat().st_size / 1e6, 1), "active": cur is not None and p == cur,
                    "used_by": uses.get(p.name.lower(), [])})
    return {"videos": out}


def video_uses():
    """lower-case file name -> what it's used for ("idle", "happy", "intensely angry", "sleeping")."""
    ch = A.cfg["character"]
    uses = {}
    cur = A.chars.idle_path(A.char_id)
    if cur:
        uses.setdefault(cur.name.lower(), []).append("idle")
    for emotion, f in (ch.get("emotion_videos") or {}).items():
        uses.setdefault(str(f).lower(), []).append(emotion)
    if ch.get("sleep_video"):
        uses.setdefault(str(ch["sleep_video"]).lower(), []).append("sleeping")
    return uses


def relink_video(old_name, new_name):
    """Point every link (idle, emotions, sleeping) from one library file name to another. True if it was idle."""
    same = lambda v: str(v or "").lower() == old_name.lower()
    over = A.chars.overrides(A.char_id)
    ch = over.setdefault("character", {})
    was_idle = same(Path(str(ch.get("idle_file") or "")).name) and bool(ch.get("idle_file"))
    if was_idle:
        ch["idle_file"] = f"idle_videos/{new_name}"
    ch["emotion_videos"] = {k: (new_name if same(v) else v) for k, v in (ch.get("emotion_videos") or {}).items()}
    if same(ch.get("sleep_video")):
        ch["sleep_video"] = new_name
    A.chars.save_overrides(A.char_id, over)
    A.cfg = A.chars.effective(A.global_cfg, A.char_id)
    PROBE_CACHE.clear()
    return was_idle


@app.post("/api/idle/rename")
async def idle_rename(body: dict):
    """Rename a video in the friend's library (and its mouth settings); every link to it follows."""
    old = A.chars.idle_dir(A.char_id) / Path(str(body.get("file", ""))).name
    stem = A.chars.clean_stem(str(body.get("name", "")).strip())
    if not old.is_file():
        return JSONResponse({"error": "no such video"}, 404)
    if not stem:
        return JSONResponse({"error": "give it a name"}, 400)
    new = old.with_name(stem + ".mp4")
    if new.exists() and new != old:
        return JSONResponse({"error": f"there is already a video called {new.name}"}, 400)
    os.replace(old, new)
    for lf in (look_file, look_default_file):
        if lf(old).exists():
            os.replace(lf(old), lf(new))
    was_idle = relink_video(old.name, new.name)
    if was_idle:
        asyncio.create_task(load_lips())               # same video content: its prepared lips are reused
    await ORCH.send({"type": "clips", **clip_settings(A.cfg)})
    log.info("renamed video %s -> %s", old.name, new.name)
    return {"ok": True, "file": new.name}


@app.get("/idle_videos/{name}")
def idle_video_file(name: str):
    p = A.chars.idle_dir(A.char_id) / Path(name).name
    if not p.is_file():
        return JSONResponse({"error": "no such video"}, 404)
    return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.post("/api/idle/select")
async def idle_select(body: dict):
    name = Path(str(body.get("file") or "")).name
    if not name:
        await use_idle(None)                              # just the photo
        return {"ok": True}
    p = A.chars.idle_dir(A.char_id) / name
    if not p.is_file():
        return JSONResponse({"error": "no such video"}, 404)
    await use_idle(p)
    return {"ok": True}


@app.post("/api/idle/upload")
async def idle_upload(file: UploadFile = File(...)):
    name = Path(file.filename or "video.mp4")
    if name.suffix.lower() != ".mp4":
        return JSONResponse({"error": "use an .mp4 video (H.264)"}, 400)
    dest = A.chars.unique_idle_name(A.char_id, name.stem)
    tmp = dest.with_suffix(".uploading")
    with open(tmp, "wb") as out:
        while chunk := await file.read(1 << 20):
            out.write(chunk)
    try:
        secs, w, h, fps = await asyncio.get_running_loop().run_in_executor(None, probe_video, tmp)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        return JSONResponse({"error": f"couldn't read that video: {e}"}, 400)
    os.replace(tmp, dest)
    await use_idle(dest)
    return {"ok": True, "file": dest.name, "seconds": secs, "width": w, "height": h, "fps": fps}


@app.post("/api/idle/remove")
async def idle_remove():
    await use_idle(None)                                  # the video stays in the library
    return {"ok": True}


# ---- friends ------------------------------------------------------------------------------------
@app.get("/api/characters")
def characters():
    return {"characters": A.chars.listing(A.char_id)}


@app.post("/api/characters")
async def new_character(body: dict):
    name = " ".join(str(body.get("name", "")).split())[:40]
    if not name:
        return JSONResponse({"error": "give your new friend a name"}, 400)
    template = ROOT / "starter" / "poppy"           # Poppy is the template for a friend made from scratch
    cid = A.chars.create(name, A.global_cfg, PLACEHOLDER_AVATAR, template if template.is_dir() else None)
    log.info("new friend created: %s (%s), from %s", name, cid, "Poppy's template" if template.is_dir() else "defaults")
    return {"ok": True, "id": cid}


SHARE_DIR = RUNTIME / "sharing"                  # export / import files in progress (cleared at start)
shutil.rmtree(SHARE_DIR, ignore_errors=True)
SHARE_DIR.mkdir(exist_ok=True)


@app.get("/api/characters/{cid}/export")
async def export_character(cid: str, memories: int = 0):
    """One .zip with the friend (face, personality, voice, videos, mouth settings); memories only if asked."""
    from starlette.background import BackgroundTask
    if cid not in A.chars.ids():
        return JSONResponse({"error": "no such friend"}, 404)
    dest = SHARE_DIR / f"export_{cid}_{int(time.time())}.zip"
    settings = A.chars.friend_settings(A.global_cfg, cid)
    name = await asyncio.get_running_loop().run_in_executor(
        None, lambda: friend_files.export_friend(A.chars.folder(cid), dest, bool(memories), VERSION, settings=settings))
    log.info("exported %s (%s memories): %.0f MB", name, "with" if memories else "without", dest.stat().st_size / 1e6)
    safe = re.sub(r'[\\/:*?"<>|]+', "_", name)
    return FileResponse(dest, media_type="application/zip",
                        filename=f"{safe} - FriendAlly friend{' (with memories)' if memories else ''}.zip",
                        background=BackgroundTask(lambda: dest.unlink(missing_ok=True)))


@app.post("/api/characters/import")
async def import_character_upload(file: UploadFile = File(...)):
    """Step 1: receive the file and say what's in it (so the window can ask about memories)."""
    token = hashlib.sha1(f"{time.time()}{file.filename}".encode()).hexdigest()[:12]
    dest = SHARE_DIR / f"import_{token}.zip"
    with open(dest, "wb") as out:
        while chunk := await file.read(1 << 20):
            out.write(chunk)
    try:
        info = await asyncio.get_running_loop().run_in_executor(None, friend_files.inspect_friend, dest)
    except Exception as e:
        dest.unlink(missing_ok=True)
        return JSONResponse({"error": str(e)}, 400)
    return {"token": token, **info}


@app.post("/api/characters/import/{token}")
async def import_character_finish(token: str, body: dict):
    """Step 2: unpack it (the ticked parts, into a new or an existing friend)."""
    src = SHARE_DIR / f"import_{re.sub(r'[^0-9a-f]', '', token)}.zip"
    if not src.exists():
        return JSONResponse({"error": "that upload has expired; choose the file again"}, 400)
    if body.get("cancel"):
        src.unlink(missing_ok=True)
        return {"ok": True}
    try:
        return await import_into(src, body)
    finally:
        src.unlink(missing_ok=True)


BACKUPS = Path(os.environ.get("FRIENDALLY_BACKUPS", ROOT / "backups"))   # a friend before an import replaced parts


async def import_into(src, body, folder_starter=False):
    """Import a friend file: everything as a new friend, or the ticked parts ("parts") into a new friend or an
    existing one ("target"), with "new_name" if the existing friend should take the imported name too."""
    loop = asyncio.get_running_loop()
    info = await loop.run_in_executor(None, friend_files.inspect_friend, src)
    have = [k for k, v in info["parts"].items() if v]
    parts = [p_ for p_ in (body.get("parts") or [k for k in have if k != "memories" or body.get("memories")])
             if p_ in have]
    target = body.get("target") or None
    if target is not None and target not in A.chars.ids():
        return JSONResponse({"error": "no such friend"}, 404)
    names = [f["name"] for f in A.chars.listing(A.char_id)]
    # "mouth" is part of "videos" (the idle video and its pack): a new friend with everything else is the whole friend
    whole = target is None and all(p_ in parts for p_ in have if p_ not in ("memories", "mouth"))
    active = target is not None and target == A.char_id
    try:
        if active:                                     # their files are open while they're loaded: let go first
            await ORCH.quiet()
            async with ORCH.mem_lock:
                A.unload_character()
        if whole and folder_starter:
            cid, name = await loop.run_in_executor(None, friend_files.add_starter, A.chars, src, names)
            res = {"id": cid, "name": name, "backup": None}
        elif whole:
            cid, name = await loop.run_in_executor(None, friend_files.import_friend, A.chars, src,
                                                   "memories" in parts, names)
            res = {"id": cid, "name": name, "backup": None}
        else:
            res = await loop.run_in_executor(None, lambda: friend_files.import_parts(
                A.chars, src, parts, target, names, body.get("new_name") or None, A.global_cfg,
                PLACEHOLDER_AVATAR, VERSION, BACKUPS))
    except Exception as e:
        log.exception("import failed")
        if active:
            await load_character({"id": target})
        return JSONResponse({"error": f"could not import: {e}"}, 400)
    log.info("imported %s from %s: %s into %s%s", info["name"], Path(src).name, ", ".join(parts),
             f"{res['name']} ({res['id']})", f", backup {res['backup']}" if res.get("backup") else "")
    if active or A.char_id is None:
        await load_character({"id": res["id"]})
    return {"ok": True, **res, "parts": parts}


IMPORTS = Path(os.environ.get("FRIENDALLY_IMPORTS", ROOT / "imports"))   # drop shared friend .zip files here
IMPORTS.mkdir(exist_ok=True)
_imports_readme = IMPORTS / "README.txt"
if not _imports_readme.exists():
    _imports_readme.write_text("Put shared FriendAlly friend files (.zip) in this folder, then open FriendAlly's\n"
                               "Settings > Friends, choose the file and press Import.\n", encoding="utf-8")


def starter_files():
    """The starter friend(s): friend files (.zip) or plain friend folders (which can carry prepared lips)."""
    d = ROOT / "starter"
    return sorted(p for p in d.iterdir() if p.suffix.lower() == ".zip" or (p / "character.yaml").exists()) \
        if d.exists() else []


def import_sources():
    """Where friend files can be imported from: imports/ (shared files), removed_friends/, starter/."""
    return {"imports": IMPORTS, "removed": friend_files.removed_dir(A.chars), "backups": BACKUPS,
            "starter": ROOT / "starter"}


@app.get("/api/imports")
async def imports_list():
    """Friend files ready to import: shared ones in the imports folder, removed friends, the starter friend."""
    out = []
    for source, folder in import_sources().items():
        files = sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.exists() else []
        if source == "starter":
            files = starter_files()
        for p in files:
            try:
                info = await asyncio.get_running_loop().run_in_executor(None, friend_files.inspect_friend, p)
                size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
                out.append({"file": p.name, "source": source, "mb": round(size / 1e6), **info})
            except Exception as e:
                out.append({"file": p.name, "source": source, "error": str(e)})
    return {"folder": str(IMPORTS), "files": out}


@app.post("/api/imports/import")
async def imports_import(body: dict):
    """Import a friend file (the file stays where it is). With no friend loaded yet, talk to them straight away."""
    folder = import_sources().get(body.get("source", "imports"), IMPORTS)
    src = folder / Path(str(body.get("file", ""))).name
    folder_starter = body.get("source") == "starter" and (src / "character.yaml").is_file()
    if not src.is_file() and not folder_starter:
        return JSONResponse({"error": "that file isn't there any more"}, 404)
    return await import_into(src, body, folder_starter)


@app.post("/api/imports/open")
def imports_open():
    """Show the imports folder in Explorer (so people can drop files into it)."""
    if sys.platform == "win32":
        os.startfile(str(IMPORTS))
    return {"ok": True, "folder": str(IMPORTS)}


@app.post("/api/characters/{cid}/remove")
async def remove_character(cid: str):
    """Off the list, kept as removed_friends/<Name>.zip (memories included) so they can be imported again.
    Removing the friend you're talking to switches to another one, or to "no friend" if it was the last."""
    if cid not in A.chars.ids():
        return JSONResponse({"error": "no such friend"}, 404)
    if cid == A.char_id:
        others = [i for i in A.chars.ids() if i != cid]
        if others:
            await load_character({"id": others[0]})
        else:
            await ORCH.quiet()
            async with ORCH.mem_lock:
                A.unload_character()
            A.global_cfg.pop("active_character", None)
            save_cfg(A.global_cfg)
            asyncio.create_task(load_lips())
            await ORCH.send({"type": "reload"})
    try:
        dest = await asyncio.get_running_loop().run_in_executor(None, friend_files.remove_friend, A.chars, cid,
                                                                VERSION, A.global_cfg)
    except Exception as e:
        log.warning("could not remove %s: %s", cid, e)
        return JSONResponse({"error": f"could not remove: {e}"}, 400)
    log.info("removed friend %s -> %s", cid, dest)
    return {"ok": True, "kept_as": dest.name, "no_friend": A.char_id is None}


BRAIN_KEYS = ("llm.model", "subconscious.model", "sleep.model", "recall.model")


async def missing_brain(cfg):
    """The friend's language models that Ollama doesn't have: {setting: model}."""
    from core.characters import _get
    have = set(await A.llm.list_models())
    return {k: _get(cfg, k) for k in BRAIN_KEYS if _get(cfg, k) and _get(cfg, k) not in have}


@app.post("/api/characters/load")
async def load_character(body: dict):
    """Switch friend; their brain (models) comes with them. A model this computer doesn't have: answered with
    "missing" so the window can ask - "download": switch after downloading (the window downloads first);
    "keep": the friend keeps today's models instead."""
    from core.characters import _get, _set
    cid = body.get("id")
    if cid not in A.chars.ids():
        return JSONResponse({"error": "no such friend"}, 404)
    target = A.chars.effective(A.global_cfg, cid)
    missing = await missing_brain(target)
    if missing and body.get("models") == "keep":
        over = A.chars.overrides(cid)
        for k in missing:
            _set(over, k, _get(A.cfg, k))
        A.chars.save_overrides(cid, over)
    elif missing:
        return JSONResponse({"missing": sorted(set(missing.values())), "name": target["character"]["name"]}, 409)
    old_models = set(ollama_models(A.cfg)) if A.char_id else set()
    await ORCH.quiet()                              # hang up on the current friend
    async with ORCH.mem_lock:
        A.load_character(cid)
    for m in old_models - set(ollama_models(A.cfg)):     # the last friend's brain: free its graphics memory
        await A.llm.unload(m)
        log.info("unloaded %s from Ollama (the new friend doesn't use it)", m)
    for m in {A.cfg["llm"]["model"], A.cfg["subconscious"]["model"]} - old_models:
        asyncio.create_task(A.llm.warm(m))
    start_exit_cleanup()
    A.global_cfg["active_character"] = cid
    save_cfg(A.global_cfg)
    if is_clone(A.cfg["tts"]) and A.tts is not None and not reference(cid):
        # a cloned voice, and this friend has no voice clip yet: make it from their description (once)
        import gc, torch
        A.tts = None
        gc.collect()
        torch.cuda.empty_cache()
        A.tts = await asyncio.get_running_loop().run_in_executor(None, make_voice, A.cfg["tts"])
    A.apply_voice()
    ORCH.greeted = False                             # the new friend says hello when the window reopens
    asyncio.create_task(load_lips(cid))
    asyncio.create_task(A.subconscious.backfill())         # their memories, findable by meaning
    await asyncio.get_running_loop().run_in_executor(None, make_fillers)
    log.info("friend loaded: %s (%s)", A.cfg["character"]["name"], cid)
    TRACE("FRIEND", f"now talking to {A.cfg['character']['name']} ({cid})")
    await ORCH.send({"type": "reload"})
    return {"ok": True}


@app.post("/api/situation/clear")
async def clear_situation():
    if A.char_id is not None:
        situation.clear(A.state)
        TRACE("SITUATION", "cleared in Settings")
    return {"ok": True}


@app.post("/api/sleep_now")
async def sleep_now():
    ORCH.last_activity = 0
    return {"ok": True}


if __name__ == "__main__":
    s = A.cfg["server"]
    uvicorn.run(app, host=s["host"], port=int(s["port"]), log_level="warning")
