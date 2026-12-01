"""MeYouTalk (2.6): a second lip-sync engine next to MuseTalk. It draws the mouth from a prepared picture library
(a "mouth pack") timed by a Qwen word aligner, for an idle video it has been calibrated for. It is installed in
its own folder next to FriendAlly (MeYouTalk-v1.1/, with its own .venv-qwen) and runs as its own process; the
app talks to it with the same WebSocket protocol as the MuseTalk worker (core/lipsync.py).

A friend's mouth pack is found by their idle video: every calibration file records the SHA-256 of the video it
was made for. Looked for, in order: <friend>/lipsync-library/ (a pack copied into the friend's folder), then
the packs inside the engine folder (assets/<name>/avatar-calibration.json, or <name>-avatar.json with its
library in assets/<name>-mouths*/)."""
import hashlib
import json
import logging
import sys
from pathlib import Path

log = logging.getLogger("meyoutalk")
_HASHES = {}                      # (path, size, mtime) -> sha256 (an idle video is hashed once)


def engine_root(app_root, configured=""):
    """The engine folder: the configured one, else MeYouTalk/ next to FriendAlly, else the newest MeYouTalk*/."""
    if configured:
        p = Path(configured)
        p = p if p.is_absolute() else Path(app_root) / p
        return p if (p / "lipsync_worker.py").exists() else None
    main = Path(app_root) / "MeYouTalk"                  # the engine's own repo (installed by Setup)
    if (main / "lipsync_worker.py").exists():
        return main
    found = sorted((p for p in Path(app_root).glob("MeYouTalk*") if (p / "lipsync_worker.py").exists()),
                   key=lambda p: p.name)
    return found[-1] if found else None


NEEDS = ("pocketsphinx", "cv2", "imageio_ffmpeg", "websockets", "psutil", "transformers")


def shared_env(root):
    """MeYouTalk can run in FriendAlly's own environment: its packages are here (requirements.txt) and the
    transformers-native aligner checkpoint is downloaded (setup)."""
    import importlib.util
    return (bool(root) and (Path(root) / "models" / "Qwen3-ForcedAligner-0.6B-hf").is_dir()
            and all(importlib.util.find_spec(m) for m in NEEDS))


def python(root):
    """FriendAlly's own Python (one environment for everything); an older MeYouTalk install's .venv-qwen if not."""
    return Path(sys.executable) if shared_env(root) else Path(root) / ".venv-qwen" / "Scripts" / "python.exe"


def installed(root):
    """The engine with its aligner model, in FriendAlly's environment or its own older one (.venv-qwen)."""
    if shared_env(root):
        return True
    return (bool(root) and python(root).exists() and (Path(root) / "models" / "Qwen3-ForcedAligner-0.6B").is_dir()
            and (Path(root) / ".venv-qwen" / "Lib" / "site-packages" / "qwen_asr").is_dir())


def video_hash(video):
    video = Path(video)
    st = video.stat()
    key = (str(video), st.st_size, st.st_mtime)
    if key not in _HASHES:
        h = hashlib.sha256()
        with open(video, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        _HASHES[key] = h.hexdigest()
    return _HASHES[key]


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _images(library):
    """The folder with the pictures + manifest.json, if it's a complete expanded13 pack."""
    for d in (Path(library) / "images", Path(library)):
        if (d / "manifest.json").exists() and _read(d / "manifest.json").get("pose_profile") == "expanded13":
            return d
    return None


VIDEO_FOLDER = "MeYouTalk Video"          # the mouth-transition videos, next to images/ in a pack


def video_folder(library):
    """<pack>/MeYouTalk Video/ (or inside its images folder), if it holds any videos."""
    for d in (Path(library) / VIDEO_FOLDER, Path(library) / "images" / VIDEO_FOLDER):
        if d.is_dir() and any(d.glob("*.mp4")):
            return d
    return None


def qualities(library):
    """standard always; transitions when the pack has the in-between pictures (mid_*.png); video when it has the
    mouth-transition videos (missing ones are reported when it loads, not hidden here)."""
    images = _images(library)
    out = ["standard", "transitions"] if images and any(images.glob("mid_*.png")) else ["standard"]
    return out + ["video"] if video_folder(library) else out


def _candidates(root):
    """(calibration, library) pairs inside the engine folder."""
    root = Path(root)
    for cal in sorted(root.glob("assets/*/avatar-calibration.json")):
        yield cal, cal.parent
    for cal in sorted(root.glob("*-avatar.json")):              # poppy-avatar.json -> assets/poppy-mouths*/
        name = cal.name[:-len("-avatar.json")]
        libs = [d for d in sorted(root.glob(f"assets/{name}-mouths*")) if _images(d)]
        if libs:
            yield cal, libs[-1]                                  # the newest complete one (v2 over v1)


def pack_corners(calibration):
    """The lip corners (frame-0 pixels) a pack's calibration puts its mouth at: the canonical corners (centre 263, 223
    -/+ half the 142-pixel mouth width, MeYouTalk's prepare_pilot.normalized_transform) mapped to the video."""
    m = _read(calibration).get("reference_to_first_frame")
    if not m:
        return None
    return [[round(m[0][0] * x + m[0][1] * 223 + m[0][2], 1), round(m[1][0] * x + m[1][1] * 223 + m[1][2], 1)]
            for x in (192.0, 334.0)]


def pack_size(calibration):
    """The Mouth size the pack was last placed at (Settings' slider; the corners already include it), 1 if none."""
    try:
        return min(max(float(_read(calibration).get("mouth_size", 1.0)), 0.6), 1.6)
    except (TypeError, ValueError):
        return 1.0


SIDE = "avatar-calibration.for-"          # a pack's placement on another idle video: avatar-calibration.for-<sha12>.json


def calibrations(library):
    """A pack's calibrations: its current one, then the ones kept for the friend's other idle videos (so switching
    back to an earlier idle video finds its placement again)."""
    lib = Path(library)
    main = lib / "avatar-calibration.json"
    return ([main] if main.exists() else []) + sorted(lib.glob(SIDE + "*.json"))


def side_calibration(library, sha):
    return Path(library) / f"{SIDE}{sha[:12]}.json"


def find_pack(root, friend_folder, video):
    """{"library", "calibration", "qualities", "name"} for this friend's idle video, or None."""
    if not video or not Path(video).exists():
        return None
    own = Path(friend_folder) / "lipsync-library"
    pairs = [(cal, own) for cal in calibrations(own)]
    if root:
        pairs += list(_candidates(root))
    want = None
    for cal, lib in pairs:
        need = _read(cal).get("video_sha256")
        if not _images(lib):
            continue
        if need:
            want = want or video_hash(video)
            if need != want:
                continue
        elif lib != own:                       # an unbound pack only counts when it's the friend's own
            continue
        return {"library": str(lib), "calibration": str(cal), "qualities": qualities(lib),
                "name": lib.name if lib != own else "lipsync-library (this friend's own)"}
    return None


def pack_info(library, calibration):
    """{"library", "calibration", "qualities", "kind"} for a complete pack, else None (kind: video / pictures)."""
    if not _images(library) or not Path(calibration).is_file():
        return None
    qs = qualities(library)
    return {"library": str(library), "calibration": str(calibration), "qualities": qs,
            "kind": "video" if "video" in qs else "pictures"}


def own_videos(folder):
    """A friend's own mouth videos waiting to become their mouth pack: <friend>/MeYouTalk Video/*.mp4 (put there by
    hand, named like the 37 base videos). {"count", "missing": [names]} or None."""
    d = Path(folder) / VIDEO_FOLDER
    have = {p.stem for p in d.glob("*.mp4")} if d.is_dir() else set()
    if not have:
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "MeYouTalk"))
    try:
        from video_mouths import STEMS
    except Exception:                                # the engine isn't there: count what's there
        return {"count": len(have), "missing": []}
    return {"count": len(have & set(STEMS)), "missing": [s for s in STEMS if s not in have]}


def all_packs(root, friends):
    """Every mouth pack on this computer that could be placed on an idle video: each friend's own (friends:
    [(id, name, folder)]) and the ones in the engine folder. [{"id", "owner", ...pack_info}]."""
    out = []
    for cid, name, folder in friends:
        lib = Path(folder) / "lipsync-library"
        info = pack_info(lib, lib / "avatar-calibration.json")
        if info:
            out.append({"id": f"friend:{cid}", "owner": name, **info})
    if root:
        for cal, lib in _candidates(root):
            info = pack_info(lib, cal)
            if info:
                out.append({"id": f"engine:{lib.name}", "owner": lib.name, **info})
    return out
