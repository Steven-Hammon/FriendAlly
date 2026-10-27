"""Full pipeline trace: every model call (complete prompt + raw output), every decision, timestamped.

Writes a human-readable log to runtime/trace/trace_<start time>.log and the same records as JSON lines
(.jsonl) for tooling. Turn ids are carried per asyncio task, so late results from an old turn are
labelled with the turn they belong to. The folder is kept under TRACE_CAP_MB: past it, the oldest 25% goes.

Privacy: what was said, the friend's identity, About the User, the situation and memories live only in the friend's
own files (which the friend exports, and which go when the friend is removed). The trace keeps the steps, timings,
models and emotions; any other text is written as "Text redacted for privacy". Only the data keys in SAFE_KEYS are
written as they are, so a new key is redacted until it is added there.
"""
import contextvars
import json
import threading
from datetime import datetime
from pathlib import Path

current_turn = contextvars.ContextVar("turn", default=0)
TRACE_CAP_MB = 20          # ~2-3 weeks of daily use; one session is usually 0.1-1.3 MB
LOG_CAP_MB = 5             # friendally.log
REDACTED = "Text redacted for privacy"
SAFE_KEYS = {"model", "options", "think", "schema", "config", "emotion", "seconds", "job", "error", "report",
             "memory_time_refreshed"}
PRIVATE_MARK = ".private_text_removed"     # in the trace folder: traces from before 2.7.8 (with text) are gone


def redact(key, value):
    """What a trace record may keep of one data value."""
    if key == "messages":
        return [{"role": m.get("role", "?"), "content": REDACTED} for m in value or []]
    if key in SAFE_KEYS or value in (None, "", [], {}):
        return value
    return REDACTED


def forget_old_private_text(folder, log_path):
    """Once: traces written before 2.7.8 held what was said, so they are deleted, and the said and replied text
    is taken out of friendally.log."""
    folder = Path(folder)
    if (folder / PRIVATE_MARK).exists():
        return
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("trace_*"):
        try:
            f.unlink()
        except OSError:
            pass
    log_path = Path(log_path)
    if log_path.exists():
        import re
        said = re.compile(r"^(.*?(?:turn \d+ heard \([^)]*\)|turn \d+ llm \d+ ms)): .*$")
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        log_path.write_text("".join(said.sub(r"\1: " + REDACTED, l) + "\n" for l in lines), encoding="utf-8")
    (folder / PRIVATE_MARK).write_text("Traces from before 2.7.8 contained private text and were deleted.\n",
                                       encoding="utf-8")


def prune_folder(folder, cap_mb=TRACE_CAP_MB, keep=()):
    """Over the cap: delete the oldest files until at least 25% of the folder is gone."""
    files = sorted((f for f in Path(folder).glob("trace_*") if f.is_file()), key=lambda f: f.stat().st_mtime)
    total = sum(f.stat().st_size for f in files)
    if total <= cap_mb * 1024 * 1024:
        return 0
    target, removed = total * 0.25, 0
    for f in files:
        if removed >= target:
            break
        if f.name in keep:
            continue
        size = f.stat().st_size
        try:
            f.unlink()
            removed += size
        except OSError:
            pass
    return removed


def trim_log(path, cap_mb=LOG_CAP_MB):
    """Over the cap: drop the oldest 25% of a single log file's lines (call before it is opened)."""
    path = Path(path)
    if not path.exists() or path.stat().st_size <= cap_mb * 1024 * 1024:
        return
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    path.write_text("".join(lines[len(lines) // 4:]), encoding="utf-8")


class Trace:
    def __init__(self):
        self.enabled = False
        self.lock = threading.Lock()
        self.txt = self.jsonl = None
        self.folder, self.writes = None, 0

    def start(self, folder, enabled=True):
        self.enabled = enabled
        if not enabled:
            return
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.folder = Path(folder)
        prune_folder(folder)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.txt = open(Path(folder) / f"trace_{stamp}.log", "a", encoding="utf-8", buffering=1)
        self.jsonl = open(Path(folder) / f"trace_{stamp}.jsonl", "a", encoding="utf-8", buffering=1)
        self.path = self.txt.name

    def __call__(self, _step, _note="", **data):
        """_step: short tag (e.g. 'VAD', 'STT', 'SUBCONSCIOUS', 'LLM'); data: anything JSON-able."""
        if not self.enabled or not self.txt:
            return
        now = datetime.now()
        turn = current_turn.get()
        data = {k: redact(k, v) for k, v in data.items()}
        rec = {"time": now.isoformat(timespec="milliseconds"), "turn": turn, "step": _step, "note": _note, **data}
        lines = [f"{now.strftime('%H:%M:%S.%f')[:-3]}  [turn {turn}]  {_step:<14} {_note}"]
        for k, v in data.items():
            lines.append(self._section(k, v))
        with self.lock:
            self.txt.write("\n".join(l for l in lines if l) + "\n")
            self.jsonl.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            self.writes += 1
            if self.writes % 500 == 0:                 # long sessions: keep the folder under its cap
                prune_folder(self.folder, keep={Path(self.txt.name).name, Path(self.jsonl.name).name})

    @staticmethod
    def _section(key, value):
        if key == "messages":
            body = "\n".join(f"  [{m['role']}]\n" + "\n".join("  | " + l for l in str(m["content"]).splitlines())
                             for m in value)
            return f"  -- messages --\n{body}"
        if key in ("schema", "options", "config"):
            text = json.dumps(value, ensure_ascii=False, default=str)       # one line: rarely interesting
        elif isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        else:
            text = str(value)
        if "\n" in text or (len(text) > 100 and key not in ("schema", "options", "config")):
            return f"  -- {key} --\n" + "\n".join("  | " + l for l in text.splitlines())
        return f"  {key}: {text}"


TRACE = Trace()
