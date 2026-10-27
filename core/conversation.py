"""Append-only conversation log and runtime state. (The prompts themselves: core/pipeline.py.)"""
import json
import os
import re
from datetime import datetime


class Conversation:
    def __init__(self, path):
        self.path = path

    def append(self, role, text, **extra):
        rec = {"role": role, "text": text, "timestamp": datetime.now().isoformat(timespec="seconds"), **extra}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def all(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def recent(self, n):
        return self.all()[-n:] if n > 0 else []

    def rewrite(self, records):
        """Only used during sleep, to trim turns that have been archived."""
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, self.path)


class State:
    """Small persistent key/value state (emotion, consolidation progress)."""

    def __init__(self, path):
        self.path = path
        self.data = {}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)


# ---- how long ago ------------------------------------------------------------------------------------------
def relative_age(iso, now=None):
    now = now or datetime.now()
    try:
        s = (now - datetime.fromisoformat(iso)).total_seconds()
    except Exception:
        return "earlier"
    if s < 90 * 60:
        return "earlier today" if s > 20 * 60 else "a little while ago"
    if s < 20 * 3600 and datetime.fromisoformat(iso).date() == now.date():
        return f"{int(s // 3600)} hours ago"
    days = (now.date() - datetime.fromisoformat(iso).date()).days
    return "yesterday" if days <= 1 else f"{days} days ago"


def _hours_since(iso):
    try:
        return (datetime.now() - datetime.fromisoformat(iso)).total_seconds() / 3600
    except Exception:
        return 0
