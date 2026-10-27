"""Long-term memory: SQLite table + FTS5 index (porter stemming) over memory text and keywords, plus optional
embeddings (an Ollama embedding model) to find memories by meaning ("my pup" finds "the user's dog")."""
import json
import re
import sqlite3
import threading
from datetime import datetime

# Words that carry no retrieval value in conversation ("do you remember where the cat was" -> "cat").
STOPWORDS = set("""a an and are as at be but by can could did do does for from had has have he her him his
how i i'm im if in into is it it's its just like me my of on or our she so that the their them then there
they this to too was we were what when where which who why will with would you your yeah okay ok um uh hmm
really about been being very got get going know think want some any all not no yes one remember remembered
recall tell told said say saying talk talked talking thing things something anything again before earlier
still also well right mean actually maybe kind sort bit lot there's that's what's don't didn't can't
whereabouts happened name way don didn doesn isn wasn aren haven""".split())

FTS_VERSION = 2          # bump when the FTS table definition changes


def now_iso():
    return datetime.now().isoformat(timespec="milliseconds")


def fts_query(text: str, extra_stop=()) -> str:
    stop = STOPWORDS | {w.lower() for w in extra_stop}
    # "my sister's name" -> sister, name: possessives/apostrophes would become phrases like "sister s" that never match
    text = re.sub(r"['’]s\b", "", text.lower()).replace("'", " ").replace("’", " ")
    words = re.findall(r"[a-z0-9]+", text)
    words = list(dict.fromkeys(w for w in words if len(w) > 2 and w not in stop))[:30]
    return " OR ".join(f'"{w}"' for w in words)

SELF = "self"            # (before 2.0) facts the friend stated about her own life, in the first person
ABOUT = ("user", "friend", "someone")     # who a memory is about (2.0: memories are about anyone)


class Memory:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS memories(
                id INTEGER PRIMARY KEY, memory_time TEXT NOT NULL, category TEXT NOT NULL,
                memory TEXT NOT NULL, keywords TEXT NOT NULL DEFAULT '[]')""")
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(memories)")}
            if "reviewed" not in cols:
                self.db.execute("ALTER TABLE memories ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")
            if "emotion" not in cols:                   # the feeling attached to it, and a second category
                self.db.execute("ALTER TABLE memories ADD COLUMN emotion TEXT NOT NULL DEFAULT ''")
                self.db.execute("ALTER TABLE memories ADD COLUMN category2 TEXT NOT NULL DEFAULT ''")
            if "about" not in cols:                     # user / friend / someone
                self.db.execute("ALTER TABLE memories ADD COLUMN about TEXT NOT NULL DEFAULT 'user'")
                self.db.execute("UPDATE memories SET about='friend' WHERE category=?", (SELF,))
            if "made_on" not in cols:                   # 2.7.9: when it was made (memory_time: last recalled)
                self.db.execute("ALTER TABLE memories ADD COLUMN made_on TEXT")
                self.db.execute("UPDATE memories SET made_on=memory_time")
            if "embedding" not in cols:                 # float32 vector + the model that made it
                self.db.execute("ALTER TABLE memories ADD COLUMN embedding BLOB")
                self.db.execute("ALTER TABLE memories ADD COLUMN embed_model TEXT")
            self._vectors = None                        # (model, ids, unit-length matrix) cache
            if self.db.execute("PRAGMA user_version").fetchone()[0] < FTS_VERSION:
                self.db.executescript("DROP TRIGGER IF EXISTS m_ai; DROP TRIGGER IF EXISTS m_ad; "
                                      "DROP TRIGGER IF EXISTS m_au; DROP TABLE IF EXISTS memories_fts;")
            self.db.executescript("""
            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                memory, keywords, content='memories', content_rowid='id', tokenize='porter unicode61');
            CREATE TRIGGER IF NOT EXISTS m_ai AFTER INSERT ON memories BEGIN
                INSERT INTO memories_fts(rowid, memory, keywords) VALUES (new.id, new.memory, new.keywords); END;
            CREATE TRIGGER IF NOT EXISTS m_ad AFTER DELETE ON memories BEGIN
                INSERT INTO memories_fts(memories_fts, rowid, memory, keywords)
                VALUES ('delete', old.id, old.memory, old.keywords); END;
            CREATE TRIGGER IF NOT EXISTS m_au AFTER UPDATE OF memory, keywords ON memories BEGIN
                INSERT INTO memories_fts(memories_fts, rowid, memory, keywords)
                VALUES ('delete', old.id, old.memory, old.keywords);
                INSERT INTO memories_fts(rowid, memory, keywords) VALUES (new.id, new.memory, new.keywords); END;
            """)
            if self.db.execute("PRAGMA user_version").fetchone()[0] < FTS_VERSION:
                self.db.execute("INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')")
                self.db.execute(f"PRAGMA user_version = {FTS_VERSION}")

    @staticmethod
    def _row(r):
        keys = r.keys()
        return {"id": r["id"], "memory_time": r["memory_time"],
                "made_on": (r["made_on"] if "made_on" in keys else None) or r["memory_time"], "category": r["category"],
                "memory": r["memory"], "keywords": json.loads(r["keywords"]),
                "category2": r["category2"] if "category2" in keys else "",
                "emotion": r["emotion"] if "emotion" in keys else "",
                "about": r["about"] if "about" in keys else "user"}

    def search(self, category, text, limit=6, extra_stop=(), exclude=()):
        """Full-text search; category=None searches every category. Returns (query, rows)."""
        q = fts_query(text, extra_stop)
        if not q:
            return q, []
        sql = ("SELECT m.* FROM memories_fts f JOIN memories m ON m.id = f.rowid WHERE memories_fts MATCH ?"
               + (" AND m.category = ?" if category else "") + " ORDER BY bm25(memories_fts) LIMIT ?")
        args = (q, category, limit + len(exclude)) if category else (q, limit + len(exclude))
        with self.lock:
            rows = self.db.execute(sql, args).fetchall()
        return q, [self._row(r) for r in rows if r["id"] not in set(exclude)][:limit]

    def add(self, category, memory, keywords, category2="", emotion="", about="user"):
        with self.lock, self.db:
            cur = self.db.execute(
                "INSERT INTO memories(memory_time, made_on, category, memory, keywords, category2, emotion, about) "
                "VALUES (?,?,?,?,?,?,?,?)", (now_iso(), now_iso(), category, memory, json.dumps(keywords),
                                            category2 or "", emotion or "", about if about in ABOUT else "user"))
            self._vectors = None
            return cur.lastrowid

    # ---- embeddings (finding memories by meaning) -------------------------------------------------------------
    def missing_vectors(self, model, limit=64):
        """Memories without an embedding from `model` (new, reworded, or made by another model)."""
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories WHERE embed_model IS NULL OR embed_model != ? LIMIT ?",
                                   (model, limit)).fetchall()
        return [self._row(r) for r in rows]

    def store_vectors(self, model, items):
        """items: [(memory id, list of floats)]."""
        import numpy as np
        with self.lock, self.db:
            self.db.executemany("UPDATE memories SET embedding=?, embed_model=? WHERE id=?",
                                [(np.asarray(v, np.float32).tobytes(), model, i) for i, v in items])
            self._vectors = None

    def vector(self, mem_id, model):
        """A memory's stored fingerprint from `model` (None if it has none yet)."""
        import numpy as np
        with self.lock:
            r = self.db.execute("SELECT embedding FROM memories WHERE id=? AND embed_model=?", (mem_id, model)).fetchone()
        return np.frombuffer(r["embedding"], np.float32) if r and r["embedding"] else None

    def nearest(self, model, vector, limit=6, category=None, exclude=()):
        """Memories closest in meaning to `vector` (cosine similarity). Returns [(similarity, row)]."""
        import numpy as np
        with self.lock:
            if self._vectors is None or self._vectors[0] != model:
                rows = self.db.execute("SELECT id, category, embedding FROM memories WHERE embed_model=?",
                                       (model,)).fetchall()
                if rows:
                    mat = np.stack([np.frombuffer(r["embedding"], np.float32) for r in rows])
                    mat /= np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9
                else:
                    mat = np.zeros((0, len(vector)), np.float32)
                self._vectors = (model, [(r["id"], r["category"]) for r in rows], mat)
            _, ids, mat = self._vectors
        if not ids:
            return []
        v = np.asarray(vector, np.float32)
        sims = mat @ (v / (np.linalg.norm(v) + 1e-9))
        out = []
        for k in np.argsort(-sims):
            mid, cat = ids[k]
            if mid in exclude or (category and cat != category):
                continue
            row = self.get(mid)
            if row:
                out.append((float(sims[k]), row))
            if len(out) >= limit:
                break
        return out

    def rewrite(self, mem_id, memory, keywords, category, memory_time=None, about=None, made_on=None):
        """Sleep tidy-up: new wording, same memory_time (only conscious recall refreshes it) and made_on (a merge
        passes the newer of the two: the combined memory holds the newer information)."""
        extra = ([("memory_time", memory_time)] if memory_time else []) + \
                ([("made_on", made_on)] if made_on else []) + ([("about", about)] if about in ABOUT else [])
        with self.lock, self.db:
            self.db.execute("UPDATE memories SET memory=?, keywords=?, category=?, reviewed=1, embedding=NULL, "
                            "embed_model=NULL" + "".join(f", {k}=?" for k, _ in extra) + " WHERE id=?",
                            (memory, json.dumps(keywords), category, *[v for _, v in extra], mem_id))
            self._vectors = None

    def mark_reviewed(self, mem_id):
        with self.lock, self.db:
            self.db.execute("UPDATE memories SET reviewed=1 WHERE id=?", (mem_id,))

    def unreviewed(self, since_iso=None, limit=10):
        """Memories sleep hasn't tidied yet, newest first (optionally only those newer than since_iso)."""
        sql = "SELECT * FROM memories WHERE reviewed=0" + (" AND COALESCE(made_on, memory_time) >= ?" if since_iso
                                                           else "") + " ORDER BY COALESCE(made_on, memory_time) DESC LIMIT ?"
        with self.lock:
            rows = self.db.execute(sql, (since_iso, limit) if since_iso else (limit,)).fetchall()
        return [self._row(r) for r in rows]

    def get(self, mem_id):
        with self.lock:
            r = self.db.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone()
        return self._row(r) if r else None

    def refresh(self, ids):
        """Conscious recall (the memory reached a reply) refreshes memory_time, so the memory survives longer:
        forgetting drops the memories recalled longest ago. made_on never changes."""
        if not ids:
            return
        with self.lock, self.db:
            self.db.executemany("UPDATE memories SET memory_time=? WHERE id=?", [(now_iso(), i) for i in ids])

    def delete(self, mem_id):
        with self.lock, self.db:
            self.db.execute("DELETE FROM memories WHERE id=?", (mem_id,))
            self._vectors = None

    def latest(self, category, limit=10):
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories WHERE category=? ORDER BY memory_time DESC LIMIT ?",
                                   (category, limit)).fetchall()
        return [self._row(r) for r in rows]

    def enforce_limits(self, categories: dict):
        """Forget the oldest memory_time entries in any category over its max_memories."""
        removed = []
        with self.lock, self.db:
            for cat, spec in categories.items():
                limit = int((spec or {}).get("max_memories", 100))
                rows = self.db.execute("SELECT id, memory FROM memories WHERE category=? ORDER BY memory_time ASC",
                                       (cat,)).fetchall()
                for r in rows[:max(0, len(rows) - limit)]:
                    self.db.execute("DELETE FROM memories WHERE id=?", (r["id"],))
                    removed.append({"id": r["id"], "category": cat, "memory": r["memory"]})
            self._vectors = None
        return removed

    def random(self, n=2):
        """A few memories picked at random (daydreaming)."""
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories ORDER BY RANDOM() LIMIT ?", (int(n),)).fetchall()
        return [self._row(r) for r in rows]

    def count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    def all(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories ORDER BY memory_time DESC").fetchall()
        return [self._row(r) for r in rows]
