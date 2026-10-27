"""The Current situation (2.4, replaces Notes): what happened just before, what each of them is doing now, and
what is planned. Updated every turn by the "situation" step, in the same request as the final emotion and Imagine
(core/subconscious.py). Kept in state["situation"] with when each part was noted; a part that finishes is queued in
state["acts_done"] for the Memories step (core/forgetting_window.py)."""
from datetime import datetime

from core.conversation import relative_age

FIELDS = ("previously", "currently", "future_plans")
LABELS = {"previously": "Previously", "currently": "Currently", "future_plans": "Future plans"}
EMPTY = {"", "none", "n/a", "not established", "uncertain", "unknown", "nothing", "-"}


def age(iso, now=None):
    """'just now', '5 minutes ago', then the conversation's own wording ('2 hours ago', 'yesterday')."""
    now = now or datetime.now()
    try:
        s = (now - datetime.fromisoformat(iso)).total_seconds()
    except Exception:
        return ""
    if s < 120:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} minutes ago"
    return relative_age(iso, now)


def text(state, now=None):
    """The situation as the steps see it, each part with how long ago it was noted ('' = nothing yet)."""
    sit = state.get("situation") or {}
    lines = []
    for f in FIELDS:
        value = " ".join(str(sit.get(f) or "").split())
        if not value:
            continue
        when = age(sit.get(f + "_at", ""), now)
        if f == "currently" and when and when != "just now":
            when = "since " + when
        lines.append(f"{LABELS[f]}{f' ({when})' if when else ''}: {value}")
    return "\n".join(lines)


def take(state, out, now=None):
    """Apply the step's answer. Returns what finished (moved to 'previously'), or ''."""
    if not out.get("changed"):
        return ""
    now = (now or datetime.now()).isoformat(timespec="seconds")
    sit = dict(state.get("situation") or {})
    finished = ""
    for f in FIELDS:
        value = " ".join(str(out.get(f) or "").split())[:600]
        if not value or value == sit.get(f):
            continue
        if f == "previously" and value.lower().strip(" .") not in EMPTY:
            finished = value
        sit[f], sit[f + "_at"] = value, now
    if sit != (state.get("situation") or {}):
        state.set("situation", sit)
    if finished:
        state.set("acts_done", (state.get("acts_done") or [])[-9:] + [{"text": finished, "date": now}])
    return finished


def clear(state):
    state.set("situation", {})
    state.set("acts_done", [])
