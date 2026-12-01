"""Friends (characters). Each friend is a folder under characters/:

    characters/<id>/character.yaml   personal settings (name, voice, emotions, memory personality, ...)
    characters/<id>/identity.md      personality text
    characters/<id>/avatar.*         face
    characters/<id>/idle_videos/     the friend's idle videos (made in the studio or uploaded); character.idle_file
                                     says which one is in use ("" = just the photo)
    characters/<id>/data/            memories, conversation, summary, mood (never shared between friends)

config.yaml holds the shared settings (models, microphone, timing, voice engine) and `active_character`.
A friend's settings are layered over the shared ones; unloading a friend never deletes anything.
"""
import copy
import re
import shutil
from datetime import datetime
from pathlib import Path

import yaml

# Settings that belong to a friend rather than to the computer.
# Everything about a friend (saved in their character.yaml and exported with them). The rest of config.yaml is
# about this computer: models, hearing, voice engine, lip-sync quality, the app window.
CHAR_KEYS = ["character", "tts.voice", "tts.speed", "tts.qwen.voice_description", "tts.qwen.temperature",
             "tts.qwen.clone_temperature", "tts.qwen.clone_emotion", "fillers", "kokoro_fillers",
             "emotion", "memory", "daydream", "llm.temperature", "conversation.maximum_sentences",
             # the brain stays with the friend (2.5): switching friends switches models
             "llm.model", "llm.think", "subconscious.model", "sleep.model", "recall.model",
             "conversation.max_reply_tokens", "conversation.recent_turns", "conversation.leave_lines", "conversation.greet_on_start",
             "conversation.sleep_after_seconds", "sleep.review_hours", "sleep.review_batch"]
DATA_FILES = ["memory.sqlite", "conversation.jsonl", "state.json", "archive.jsonl", "conversation_archive.jsonl"]
INTENSITIES = ["slightly", "moderately", "intensely"]      # three strengths per emotion


def normalize_intensities(over):
    """Older settings had four strengths (slightly / moderately / strongly / intensely). Now three: "strongly"
    becomes "intensely", in the strength list and in emotion-video links ("strongly angry" -> "intensely angry").
    Returns True if anything changed."""
    changed = False
    emo = over.get("emotion") if isinstance(over.get("emotion"), dict) else None
    # only the exact old list: this runs at every start, and a friend's own strengths may well include "strongly"
    if emo and list(emo.get("intensity") or []) == ["slightly", "moderately", "strongly", "intensely"]:
        emo["intensity"] = list(INTENSITIES)
        changed = True
    vids = (over.get("character") or {}).get("emotion_videos")
    if changed and isinstance(vids, dict):
        for k in [k for k in vids if k.startswith("strongly ")]:
            new = "intensely " + k[len("strongly "):]
            if new not in vids:
                vids[new] = vids[k]
            del vids[k]
            changed = True
    return changed


NEW_IDENTITY = ("Name: {name}\nGender: not stated\nAge: not stated\n"
                "Role: the user's friend, who lives on their computer and keeps them company\n"
                "Description: warm, curious, friendly and informal\n"
                "Preferences: easy, natural chit-chat; genuinely interested in the user's day\n"
                "Relationship to the user: a close friend\n")


def _get(d, path):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _set(d, path, value):
    keys = path.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


class Characters:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def folder(self, cid):
        return self.root / cid

    def data(self, cid):
        d = self.folder(cid) / "data"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def ids(self):
        return sorted(p.name for p in self.root.iterdir() if (p / "character.yaml").exists())

    def overrides(self, cid):
        with open(self.folder(cid) / "character.yaml", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def save_overrides(self, cid, over):
        with open(self.folder(cid) / "character.yaml", "w", encoding="utf-8") as f:
            yaml.safe_dump(over, f, sort_keys=False, allow_unicode=True)

    def effective(self, global_cfg, cid):
        return _merge(global_cfg, self.overrides(cid))

    def friend_settings(self, global_cfg, cid):
        """All of a friend's own settings, including the ones they still share with this computer's defaults."""
        return self.split(self.effective(global_cfg, cid), {})[1]

    def split(self, effective, global_cfg):
        """Settings page sends one merged config: friend keys go to character.yaml, the rest to config.yaml."""
        glob, over = copy.deepcopy(effective), {}
        for path in CHAR_KEYS:
            v = _get(effective, path)
            if v is not None:
                _set(over, path, copy.deepcopy(v))
                _set(glob, path, copy.deepcopy(_get(global_cfg, path)))   # shared defaults stay as they were
        return glob, over

    def listing(self, active):
        out = []
        for cid in self.ids():
            try:
                name = (self.overrides(cid).get("character") or {}).get("name", cid)
            except Exception:
                name = cid
            out.append({"id": cid, "name": name, "active": cid == active})
        return out

    def avatar_path(self, cid):
        av = (self.overrides(cid).get("character") or {}).get("avatar", "")
        p = self.folder(cid) / av
        return p if av and p.exists() else None

    # ---- idle videos ---------------------------------------------------------------------------------------
    def idle_dir(self, cid):
        d = self.folder(cid) / "idle_videos"
        d.mkdir(exist_ok=True)
        return d

    def idle_path(self, cid):
        """The idle video in use, or None (the photo is shown)."""
        rel = (self.overrides(cid).get("character") or {}).get("idle_file") or ""
        p = self.folder(cid) / rel
        return p if rel and p.is_file() else None

    def set_idle(self, cid, path):
        over = self.overrides(cid)
        over.setdefault("character", {})["idle_file"] = \
            Path(path).relative_to(self.folder(cid)).as_posix() if path else ""
        self.save_overrides(cid, over)

    def idle_videos(self, cid):
        return sorted(self.idle_dir(cid).glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)

    @staticmethod
    def clean_stem(stem):
        return re.sub(r"[^A-Za-z0-9 _.()-]+", "_", str(stem)).strip(" ._") or "video"

    def unique_idle_name(self, cid, stem):
        """A free name in the library: Angry.mp4, then Angry(1).mp4, Angry(2).mp4 ..."""
        stem = self.clean_stem(stem)
        d, n = self.idle_dir(cid), 1
        p = d / f"{stem}.mp4"
        while p.exists():
            p, n = d / f"{stem}({n}).mp4", n + 1
        return p

    def migrate_intensities(self, cid):
        over = self.overrides(cid)
        if normalize_intensities(over):
            self.save_overrides(cid, over)

    def migrate_idle(self, cid):
        """Older versions kept idle.mp4 (+ idle_previous.mp4, ...) loose in the friend's folder: move them into
        idle_videos/ once and remember which one was in use."""
        over = self.overrides(cid)
        if "idle_file" in (over.get("character") or {}):
            return
        folder, active = self.folder(cid), None
        for p in sorted(folder.glob("idle*.mp4")):
            if p.name == "idle_candidate.mp4":
                continue
            stem = p.stem if p.stem not in ("idle", "idle_previous") else \
                f"idle_{datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d_%H%M}"
            dest = self.unique_idle_name(cid, stem)
            shutil.move(str(p), str(dest))                     # a move keeps the date (and the lip-sync prep)
            if p.name == "idle.mp4":
                active = dest
        self.idle_dir(cid)
        self.set_idle(cid, active)

    def slug_for(self, name):
        return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "friend"

    def apply_renames(self, active=None):
        """A friend renamed by an import gets a folder to match, at the start (while a friend is loaded, their
        files are open). Returns the active friend's id afterwards."""
        for cid in self.ids():
            over = self.overrides(cid)
            ch = over.get("character") or {}
            if not ch.pop("rename_folder", False):
                continue
            new = self.slug_for(ch.get("name", cid))
            if new != cid and not self.folder(new).exists():
                try:
                    self.folder(cid).rename(self.folder(new))
                    active = new if active == cid else active
                    cid = new
                except OSError:
                    ch["rename_folder"] = True          # in use: try again next time
            self.save_overrides(cid, over)
        return active

    def create(self, name, global_cfg, placeholder: Path, template: Path = None):
        """A new friend. With a template (starter Poppy's folder): her settings, prompts (Rules with the safety
        line) and identity with the name swapped, but not her face, videos or memories; the user edits from there."""
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "friend"
        cid, n = slug, 2
        while self.folder(cid).exists():
            cid, n = f"{slug}_{n}", n + 1
        f = self.folder(cid)
        f.mkdir(parents=True)
        self.data(cid)
        tpl = {}
        if template is not None and (Path(template) / "character.yaml").exists():
            tpl = yaml.safe_load((Path(template) / "character.yaml").read_text(encoding="utf-8")) or {}
            normalize_intensities(tpl)
        over = {}
        for path in CHAR_KEYS:
            v = _get(global_cfg, path)
            if v is not None:
                _set(over, path, copy.deepcopy(v))
            t = _get(tpl, path)
            if t is not None and path != "character":
                _set(over, path, copy.deepcopy(t))
        over["character"] = {k: copy.deepcopy(v) for k, v in (tpl.get("character") or {}).items()
                             if k in ("emotion_fade_ms", "emotion_hold_s", "emotion_after_talk")}
        over["character"].update({"name": name, "identity_file": "identity.md",
                                  "avatar": "avatar" + placeholder.suffix})
        shutil.copy(placeholder, f / ("avatar" + placeholder.suffix))
        ident = NEW_IDENTITY.format(name=name)
        if tpl and (Path(template) / "identity.md").exists():
            old = (tpl.get("character") or {}).get("name", "")
            ident = (Path(template) / "identity.md").read_text(encoding="utf-8")
            if old:
                ident = re.sub(rf"\b{re.escape(old)}\b", name, ident)
        (f / "identity.md").write_text(ident, encoding="utf-8")
        if template is not None and (Path(template) / "voice").is_dir():      # her (cloned) voice to start with
            shutil.copytree(Path(template) / "voice", f / "voice")
        for pf in ("prompts.json",):                 # her prompts become this friend's own and their defaults
            if template is not None and (Path(template) / pf).exists():
                shutil.copy2(Path(template) / pf, f / "prompts.json")
                shutil.copy2(Path(template) / pf, f / "prompts.default.json")
        self.save_overrides(cid, over)
        return cid

    def migrate_legacy(self, global_cfg, root: Path, runtime: Path):
        """First run with friends: turn the single existing character (+ its runtime data) into characters/<id>."""
        if self.ids():
            return None
        ch = global_cfg.get("character", {})
        name = ch.get("name", "Friend")
        cid = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "friend"
        f = self.folder(cid)
        f.mkdir(parents=True, exist_ok=True)
        data = self.data(cid)
        over = {}
        for path in CHAR_KEYS:
            v = _get(global_cfg, path)
            if v is not None:
                _set(over, path, copy.deepcopy(v))
        ident = root / ch.get("identity_file", "character/identity.md")
        (f / "identity.md").write_text(ident.read_text(encoding="utf-8") if ident.exists()
                                       else NEW_IDENTITY.format(name=name), encoding="utf-8")
        av = root / ch.get("avatar", "")
        av_name = "avatar" + (av.suffix if av.is_file() else ".svg")
        if av.is_file():
            shutil.copy(av, f / av_name)
        over["character"].update({"identity_file": "identity.md", "avatar": av_name})
        self.save_overrides(cid, over)
        for name_ in DATA_FILES:
            if (runtime / name_).exists():
                shutil.move(str(runtime / name_), str(data / name_))
        for old in runtime.glob("old_*"):
            if old.is_dir():
                shutil.move(str(old), str(data / old.name))
        return cid
