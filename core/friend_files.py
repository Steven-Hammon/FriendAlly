"""Sharing friends: export a friend to one .zip, import it on another computer, remove a friend from the list.

A friend file is a zip with:
    friendally_friend.json      what it is (name, FriendAlly version, whether memories are inside)
    character.yaml, identity.md, avatar.*
    prompts.json                their Prompt Builder steps (only if they differ from FriendAlly's own)
    idle_videos/*.mp4 (+ *.look.json)    idle and emotion videos with their mouth settings
    lipsync-library/...         the MeYouTalk mouth pack made for the idle video (calibration, pictures, the mouth
                                videos), only if it matches the idle video
    data/...                    memories, conversations, About the User - only if the person exporting chose to include them
Lip-sync preparation (lipsync/) is not included: it is rebuilt on the new computer.

Importing can take the whole friend (a new friend) or only some PARTS of it, into a new or an existing friend:
    identity   identity text, photo, voice
    prompts    the steps and stored entries, brain (models), conversation style, memory settings (never the emotions)
    videos     emotions and videos as one: the videos, the emotions, their strengths and default, which video each
               shows (all replaced, as in the file), idle and sleeping videos, mouth looks (with their defaults),
               crossfade and hold, the mouth pack
    mouth      only the idle video, its mouth looks (both engines, with their defaults) and the MeYouTalk mouth pack:
               the emotion videos, emotions and memories stay as they are
    memories   memories, conversations, the Current situation, About the User (they replace, never merge)
Before anything of an existing friend is replaced, the whole friend is saved to backups/<Name> <date time>.zip.
"""
import copy
import json
import re
import shutil
import sqlite3
import time
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

import yaml

MANIFEST = "friendally_friend.json"
FORMAT = 1
DATA_FILES = ("memory.sqlite", "conversation.jsonl", "state.json", "archive.jsonl", "conversation_archive.jsonl",
              "about_you.md")
_ALLOWED = re.compile(r"^(character\.yaml|identity\.md|prompts\.json|voice/reference\.(wav|json)|avatar\.(png|jpe?g|webp|gif|svg)|"
                      r"idle_videos/[^/]+\.(mp4|look\.json|look\.default\.json)|data/.+|"
                      r"lipsync-library/(avatar-calibration\.json|mouths\.png|images/[^/]+\.(png|json)|"
                      r"(images/)?MeYouTalk Video/[^/]+\.mp4))$", re.IGNORECASE)
PACK = "lipsync-library"


def pack_files(folder: Path, over):
    """The friend's MeYouTalk mouth pack as (file, name in the zip) pairs (relative to the friend's folder), if it is
    placed on their idle video (a pack only placed on an earlier idle video would be no use on the other computer).
    When that placement is one kept for switching back (avatar-calibration.for-<sha>.json), it goes in the file as
    the pack's avatar-calibration.json."""
    from core import meyoutalk
    lib = Path(folder) / PACK
    idle = Path(folder) / str((over.get("character") or {}).get("idle_file") or "")
    cal = None
    for c in meyoutalk.calibrations(lib):
        try:
            need = json.loads(c.read_text(encoding="utf-8-sig")).get("video_sha256")
        except (OSError, ValueError):
            continue
        if not need or (idle.is_file() and meyoutalk.video_hash(idle) == need):
            cal = c
            break
    if cal is None:
        return []
    main = f"{PACK}/avatar-calibration.json"
    files = [(rel, rel) for rel in sorted(p.relative_to(folder).as_posix() for p in lib.rglob("*") if p.is_file())
             if _ALLOWED.match(rel) and rel != main]
    return files + [(cal.relative_to(folder).as_posix(), main)]


def export_friend(folder: Path, dest: Path, memories: bool, version: str, everything=False, settings=None):
    """Write the friend in `folder` to the zip `dest`. Videos are stored as they are (already compressed).
    settings: all of the friend's own settings (Characters.friend_settings), so the file holds the ones they
    still share with this computer's defaults too (conversation style, prompts...).
    everything=True (removing a friend): also every other file in data/, e.g. "Start fresh" archives."""
    folder = Path(folder)
    over = yaml.safe_load((folder / "character.yaml").read_text(encoding="utf-8")) or {}
    if settings:
        from core.characters import _merge
        over = _merge(settings, over)
    name = (over.get("character") or {}).get("name", folder.name)
    manifest = {"format": FORMAT, "app": "FriendAlly", "version": version, "name": name,
                "exported": datetime.now().isoformat(timespec="seconds"), "memories": bool(memories)}
    with zipfile.ZipFile(dest, "w") as z:
        z.writestr(MANIFEST, json.dumps(manifest, indent=1))
        z.writestr("character.yaml", yaml.safe_dump(over, sort_keys=False, allow_unicode=True))
        for p in [folder / "identity.md", *folder.glob("avatar.*")]:
            if p.is_file():
                z.write(p, p.name, compress_type=zipfile.ZIP_DEFLATED)
        for p in sorted((folder / "voice").glob("reference.*")) if (folder / "voice").exists() else []:
            z.write(p, f"voice/{p.name}", compress_type=zipfile.ZIP_DEFLATED)      # their cloned voice
        if (folder / "prompts.json").exists() or (folder / "prompts.default.json").exists():
            from core import pipeline
            data = pipeline.Prompts(folder).current()
            z.writestr("prompts.json", json.dumps({"version": pipeline.VERSION, **data}, indent=1, ensure_ascii=False))
        vids = folder / "idle_videos"
        used = used_videos(over)                    # only videos linked to idle / emotions / sleeping
        for p in sorted(vids.glob("*")) if vids.exists() else []:
            if p.suffix.lower() == ".mp4" and p.name.lower() in used:
                z.write(p, f"idle_videos/{p.name}", compress_type=zipfile.ZIP_STORED)
            elif ".look" in p.name and p.name.endswith(".json") and look_video(p.name) in used:
                z.write(p, f"idle_videos/{p.name}", compress_type=zipfile.ZIP_DEFLATED)
        for rel, arc in pack_files(folder, over):    # pictures and videos: already compressed
            z.write(folder / rel, arc, compress_type=zipfile.ZIP_DEFLATED if rel.endswith(".json") else zipfile.ZIP_STORED)
        if memories:
            data = folder / "data"
            for n in DATA_FILES:
                p = data / n
                if not p.is_file():
                    continue
                if n == "memory.sqlite":            # consistent copy even while the friend is talking
                    tmp = dest.with_suffix(".sqlite.tmp")
                    src, dst = sqlite3.connect(str(p)), sqlite3.connect(str(tmp))
                    try:
                        src.backup(dst)
                    finally:
                        src.close()
                        dst.close()
                    z.write(tmp, f"data/{n}", compress_type=zipfile.ZIP_DEFLATED)
                    tmp.unlink(missing_ok=True)
                else:
                    z.write(p, f"data/{n}", compress_type=zipfile.ZIP_DEFLATED)
            if everything:
                for p in sorted(data.rglob("*")) if data.exists() else []:
                    rel = p.relative_to(data).as_posix()
                    if p.is_file() and rel not in DATA_FILES and not rel.endswith(".tmp"):
                        z.write(p, f"data/{rel}", compress_type=zipfile.ZIP_DEFLATED)
    return name


def look_video(name):
    """The video a look file belongs to: "Idle.look.json" and "Idle.meyoutalk.look.json" (MeYouTalk's own) are
    both Idle.mp4's (lower case)."""
    base = name.split(".look")[0]
    if base.lower().endswith(".meyoutalk"):
        base = base[:-len(".meyoutalk")]
    return base.lower() + ".mp4"


def used_videos(over):
    """Lower-case file names of the videos a friend actually uses (idle, emotion clips, sleeping)."""
    ch = over.get("character") or {}
    names = {Path(str(ch.get("idle_file") or "")).name, str(ch.get("sleep_video") or "")}
    names |= {str(v) for v in (ch.get("emotion_videos") or {}).values()}
    return {n.lower() for n in names if n}


def inspect_friend(path: Path):
    """What's in a friend file (or friend folder): {name, memories, version, videos} (ValueError if it isn't one)."""
    path = Path(path)
    if path.is_dir():
        over = yaml.safe_load((path / "character.yaml").read_text(encoding="utf-8")) or {}
        videos = len(list((path / "idle_videos").glob("*.mp4")))
        names = [p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()]
        idle = _idle_name(over, names)
        return {"name": (over.get("character") or {}).get("name", path.name), "memories": False, "version": "",
                "videos": videos, "pack": pack_kind(names),
                "parts": {"identity": True, "prompts": True, "videos": videos > 0, "mouth": bool(idle),
                          "memories": False}}
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "character.yaml" not in names:
                raise ValueError("this isn't a FriendAlly friend file (no character.yaml inside)")
            manifest = json.loads(z.read(MANIFEST)) if MANIFEST in names else {}
            over = yaml.safe_load(z.read("character.yaml")) or {}
    except zipfile.BadZipFile:
        raise ValueError("this isn't a zip file")
    has_data = any(n.startswith("data/") and n[5:] in DATA_FILES for n in names)
    videos = sum(1 for n in names if n.startswith("idle_videos/") and n.lower().endswith(".mp4"))
    return {"name": manifest.get("name") or (over.get("character") or {}).get("name", "Friend"),
            "memories": has_data, "version": manifest.get("version", "?"), "videos": videos, "pack": pack_kind(names),
            "parts": {"identity": True, "prompts": True, "videos": videos > 0,
                      "mouth": bool(_idle_name(over, names)), "memories": has_data}}


def _idle_name(over, names):
    """The idle video's path inside a friend file / folder ("idle_videos/Idle.mp4"), if it's there."""
    n = "idle_videos/" + Path(str((over.get("character") or {}).get("idle_file") or "")).name
    return n if n != "idle_videos/" and n in names else None


def pack_kind(names):
    """What mouth pack a friend file holds: "video" (with mouth videos), "pictures", or None."""
    if f"{PACK}/avatar-calibration.json" not in names:
        return None
    return "video" if any("/MeYouTalk Video/" in n and n.lower().endswith(".mp4") for n in names) else "pictures"


def _safe_members(z):
    """Only the files a friend consists of, with plain relative paths (nothing outside the friend's folder)."""
    for info in z.infolist():
        n = info.filename
        p = PurePosixPath(n)
        if info.is_dir() or p.is_absolute() or ".." in p.parts or ":" in n or "\\" in n:
            continue
        if _ALLOWED.match(n):
            yield info


def import_friend(chars, path: Path, memories: bool, existing_names):
    """Unpack a friend file as a new friend (never over an existing one). Returns (id, name)."""
    info = inspect_friend(path)
    name = info["name"]
    name = unique_name(name, existing_names)
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "friend"
    cid, n = slug, 2
    while chars.folder(cid).exists():
        cid, n = f"{slug}_{n}", n + 1
    folder = chars.folder(cid)
    tmp = folder.with_name(folder.name + ".importing")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(path) as z:
            for m in _safe_members(z):
                if m.filename.startswith("data/") and not memories:
                    continue
                target = tmp / m.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(m) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
        (tmp / "data").mkdir(exist_ok=True)
        over = yaml.safe_load((tmp / "character.yaml").read_text(encoding="utf-8")) or {}
        over.setdefault("character", {})["name"] = name
        from core.characters import normalize_intensities
        normalize_intensities(over)                 # older files: four strengths -> three
        keep_arrival_looks(tmp)
        arrival_prompts(tmp, over.pop("prompts", None))
        (tmp / "character.yaml").write_text(yaml.safe_dump(over, sort_keys=False, allow_unicode=True), encoding="utf-8")
        tmp.rename(folder)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return cid, name


def unique_name(name, existing_names):
    """Two Poppys: the new one is "Poppy 2"."""
    taken = {n.lower() for n in existing_names}
    base, n = name, 2
    while name.lower() in taken:
        name, n = f"{base} {n}", n + 1
    return name


def keep_arrival_looks(folder):
    """A friend's mouth look as it arrives (imported, or the starter) becomes each video's defaults: the "Default"
    buttons in Settings go back to how the friend came, not to FriendAlly's generic look."""
    for look in Path(folder).glob("idle_videos/*.look.json"):
        default = look.with_name(look.name[:-len(".look.json")] + ".look.default.json")
        if not default.exists():
            shutil.copy2(look, default)


def removed_dir(chars):
    d = chars.root.parent / "removed_friends"
    d.mkdir(exist_ok=True)
    return d


def archive_folder(folder: Path, dest_root: Path, version: str, settings=None):
    """Zip a friend's whole folder (memories included) as removed_friends/<Name>.zip, then delete the folder.
    Removing the same friend again replaces their zip (no pile of copies). The folder is only deleted after
    the zip has been checked."""
    folder = Path(folder)
    over = yaml.safe_load((folder / "character.yaml").read_text(encoding="utf-8")) or {}
    name = (over.get("character") or {}).get("name", folder.name)
    safe = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or folder.name
    dest = dest_root / f"{safe}.zip"
    tmp = dest_root / f"{safe}.zip.tmp"
    export_friend(folder, tmp, memories=True, version=version, everything=True, settings=settings)
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() is not None:
            raise RuntimeError("the removed friend's zip didn't check out; nothing was deleted")
    tmp.replace(dest)
    # All or nothing: move the whole folder out first (one step), then delete it. A file still open (e.g. the
    # lip-sync reading a video) makes the move fail as a whole, so a friend is never left half-deleted.
    hold = dest_root / f".deleting_{folder.name}_{int(time.time())}"
    for _ in range(20):
        try:
            folder.rename(hold)
            break
        except OSError:
            time.sleep(0.5)
    else:
        raise RuntimeError("some of their files are still in use (the lips may be preparing); try again in a "
                           "moment. Nothing was deleted.")
    shutil.rmtree(hold, ignore_errors=True)
    return dest


def remove_friend(chars, cid, version, global_cfg=None):
    """Take a friend off the list: removed_friends/<Name>.zip, ready to import again later."""
    settings = chars.friend_settings(global_cfg, cid) if global_cfg else None
    return archive_folder(chars.folder(cid), removed_dir(chars), version, settings)


def zip_removed_folders(chars, version):
    """Older versions moved removed friends as folders: turn those into importable zips."""
    out = []
    d = removed_dir(chars)
    for f in sorted(d.iterdir()):
        if f.is_dir() and f.name.startswith(".deleting_"):     # a removal that was cut short: already zipped
            shutil.rmtree(f, ignore_errors=True)
            continue
        if f.is_dir() and (f / "character.yaml").exists():
            out.append(archive_folder(f, d, version))
    return out


def add_starter(chars, src: Path, existing_names=()):
    """The starter friend: a friend file (.zip, without memories) or a plain friend folder. Returns (id, name)
    or (None, None) if `src` is neither."""
    src = Path(src)
    if src.is_file() and src.suffix.lower() == ".zip":
        return import_friend(chars, src, memories=False, existing_names=list(existing_names))
    if src.is_dir() and (src / "character.yaml").exists():
        over = yaml.safe_load((src / "character.yaml").read_text(encoding="utf-8")) or {}
        name = unique_name((over.get("character") or {}).get("name", src.name), existing_names)
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "friend"
        cid, n = slug, 2
        while chars.folder(cid).exists():
            cid, n = f"{slug}_{n}", n + 1
        shutil.copytree(src, chars.folder(cid), ignore=shutil.ignore_patterns("data", "*.tmp"))
        (chars.folder(cid) / "data").mkdir(exist_ok=True)
        keep_arrival_looks(chars.folder(cid))
        arrival_prompts(chars.folder(cid))
        if name != (over.get("character") or {}).get("name"):
            over.setdefault("character", {})["name"] = name
            (chars.folder(cid) / "character.yaml").write_text(
                yaml.safe_dump(over, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return cid, name
    return None, None


# ---- importing parts of a friend -------------------------------------------------------------------------------
PARTS = ("identity", "prompts", "videos", "mouth", "memories")
IDENTITY_KEYS = ["tts.voice", "tts.speed", "tts.qwen.voice_description", "tts.qwen.temperature",
                 "tts.qwen.clone_temperature", "tts.qwen.clone_emotion", "fillers",
                 "kokoro_fillers"]
PROMPT_KEYS = ["llm.temperature", "llm.model", "llm.think", "subconscious.model", "sleep.model", "recall.model",
               "conversation.maximum_sentences", "conversation.max_reply_tokens",
               "conversation.recent_turns", "conversation.greet_on_start",
               "conversation.sleep_after_seconds", "sleep.review_hours", "sleep.review_batch", "memory",
               "daydream"]
# emotions belong with their videos: importing prompts never touches them (it broke a friend's video links)
VIDEO_KEYS = ["character.idle_file", "character.sleep_video", "character.emotion_fade_ms",
              "character.emotion_hold_s", "character.emotion_sound", "character.emotion_volume",
              "emotion.available", "emotion.intensity", "emotion.default"]


def arrival_prompts(folder, old=None):
    """A friend's prompts as they arrive become their defaults (Restore default prompts goes back to them).
    old: prompts from a friend file made before 2.0 (templates), carried over where they map."""
    from core import pipeline
    folder = Path(folder)
    (folder / "prompts.default.json").unlink(missing_ok=True)
    if isinstance(old, dict) and old and not (folder / "prompts.json").exists():
        pipeline.migrate_old(folder, old)
    pipeline.Prompts(folder).make_defaults()


class _Source:
    """A friend file (.zip) or a friend folder, read the same way."""

    def __init__(self, path):
        self.path = Path(path)
        self.zip = None if self.path.is_dir() else zipfile.ZipFile(self.path)

    def names(self):
        if self.zip:
            return [m.filename for m in _safe_members(self.zip)]
        return [p.relative_to(self.path).as_posix() for p in self.path.rglob("*")
                if p.is_file() and _ALLOWED.match(p.relative_to(self.path).as_posix())]

    def read(self, name):
        return self.zip.read(name) if self.zip else (self.path / name).read_bytes()

    def copy(self, name, dest):
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if self.zip:
            with self.zip.open(name) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
        else:
            shutil.copy2(self.path / name, dest)

    def close(self):
        if self.zip:
            self.zip.close()


def backup_friend(folder, backups: Path, version, settings=None):
    """The whole friend (memories included) as backups/<Name> <date time>.zip, before anything is replaced."""
    folder = Path(folder)
    over = yaml.safe_load((folder / "character.yaml").read_text(encoding="utf-8")) or {}
    name = (over.get("character") or {}).get("name", folder.name)
    safe = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or folder.name
    backups.mkdir(parents=True, exist_ok=True)
    dest = backups / f"{safe} {datetime.now():%Y-%m-%d %H-%M-%S}.zip"
    export_friend(folder, dest, memories=True, version=version, everything=True, settings=settings)
    return dest


def import_parts(chars, path, parts, target=None, existing_names=(), new_name=None, global_cfg=None,
                 placeholder=None, version="", backups=None):
    """Import the ticked parts of a friend file into a new friend (target None) or an existing one.
    new_name: an existing friend also takes this name (their folder is renamed the next time FriendAlly starts).
    Returns {"id", "name", "backup"}."""
    from core.characters import _get, _set, normalize_intensities
    parts = [p_ for p_ in PARTS if p_ in set(parts)]
    if not parts:
        raise ValueError("tick at least one part to import")
    src = _Source(path)
    try:
        names = src.names()
        if "character.yaml" not in names:
            raise ValueError("this isn't a FriendAlly friend file (no character.yaml inside)")
        theirs = yaml.safe_load(src.read("character.yaml")) or {}
        normalize_intensities(theirs)
        their_name = (theirs.get("character") or {}).get("name", "Friend")
        backup = None
        if target is None:
            name = unique_name(their_name, existing_names)
            target = chars.create(name, global_cfg or {}, Path(placeholder))
        else:
            name = chars.overrides(target).get("character", {}).get("name", target)
            settings = chars.friend_settings(global_cfg, target) if global_cfg else None
            backup = backup_friend(chars.folder(target), Path(backups), version, settings)
        folder = chars.folder(target)
        over = chars.overrides(target)
        ch = over.setdefault("character", {})
        emo = over.setdefault("emotion", {})
        their_emotions = list(((theirs.get("emotion") or {}).get("available")) or [])

        if "identity" in parts:
            ident = (theirs.get("character") or {}).get("identity_file", "identity.md")
            if ident in names:
                (folder / ch.get("identity_file", "identity.md")).write_bytes(src.read(ident))
            avatars = [n for n in names if re.match(r"^avatar\.", n, re.I)]
            if avatars:
                for old in folder.glob("avatar.*"):
                    old.unlink(missing_ok=True)
                src.copy(avatars[0], folder / avatars[0])
                ch["avatar"] = avatars[0]
            for k in IDENTITY_KEYS:
                if _get(theirs, k) is not None:
                    _set(over, k, copy.deepcopy(_get(theirs, k)))
            if any(n.startswith("voice/") for n in names):        # their cloned voice comes with them
                shutil.rmtree(folder / "voice", ignore_errors=True)
                for n in names:
                    if n.startswith("voice/"):
                        src.copy(n, folder / n)

        if "prompts" in parts:
            keep = (over.get("memory") or {}).get("update_about_you")
            for k in PROMPT_KEYS:
                if _get(theirs, k) is not None:
                    _set(over, k, copy.deepcopy(_get(theirs, k)))
            if keep is not None:
                over.setdefault("memory", {})["update_about_you"] = keep
            (folder / "prompts.json").unlink(missing_ok=True)
            if "prompts.json" in names:
                (folder / "prompts.json").write_bytes(src.read("prompts.json"))
            arrival_prompts(folder, theirs.get("prompts"))

        if "videos" in parts:
            vids = folder / "idle_videos"
            vids.mkdir(exist_ok=True)
            for n in names:
                if n.startswith("idle_videos/"):          # same name: theirs replaces ours (with its look)
                    src.copy(n, folder / n)
            for look in [n for n in names if n.startswith("idle_videos/") and n.endswith(".look.json")]:
                default = look[:-len(".look.json")] + ".look.default.json"
                if default not in names:                  # their look as it arrives is the new default
                    shutil.copy2(folder / look, folder / default)
            for k in VIDEO_KEYS:
                v = _get(theirs, k)
                if v is not None:
                    _set(over, k, copy.deepcopy(v))
            # the whole emotion setup as in the file (merging left the other friend's links behind)
            ch["emotion_videos"] = copy.deepcopy((theirs.get("character") or {}).get("emotion_videos") or {})
            if their_emotions:
                emo["available"] = their_emotions

        if "mouth" in parts and "videos" not in parts:   # only the idle video, its looks and the pack
            idle = _idle_name(theirs, names)
            if idle:
                stem = idle[len("idle_videos/"):-len(".mp4")]
                (folder / "idle_videos").mkdir(exist_ok=True)
                for n in names:
                    if n == idle or (n.startswith(f"idle_videos/{stem}.") and n.endswith(".json") and ".look" in n):
                        src.copy(n, folder / n)
                for n in [n for n in names if n.startswith(f"idle_videos/{stem}.") and n.endswith(".look.json")]:
                    default = n[:-len(".look.json")] + ".look.default.json"
                    if default not in names:
                        shutil.copy2(folder / n, folder / default)
                ch["idle_file"] = (theirs.get("character") or {}).get("idle_file") or idle

        if ("videos" in parts or "mouth" in parts) and any(n.startswith(PACK + "/") for n in names):
            shutil.rmtree(folder / PACK, ignore_errors=True)  # the pack goes with the idle video: theirs, whole
            for n in names:
                if n.startswith(PACK + "/"):
                    src.copy(n, folder / n)

        if "memories" in parts:                           # replace, never merge
            data = folder / "data"
            for n in DATA_FILES:
                (data / n).unlink(missing_ok=True)
            for n in names:
                if n.startswith("data/"):
                    src.copy(n, folder / n)
            data.mkdir(exist_ok=True)

        if new_name and new_name != name:
            ch["name"] = name = new_name
            ch["rename_folder"] = True
        chars.save_overrides(target, over)
        return {"id": target, "name": name, "backup": backup.name if backup else None}
    finally:
        src.close()
