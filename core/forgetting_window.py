"""Memory making (awake, right after a reply), by two steps of the Prompt Builder (core/pipeline.py, group
"Memory making"):
  1. Memories: what's worth remembering, from the parts of the Current situation that finished (core/situation.py)
     and from the lines that scroll out of the memory window (`conversation.recent_turns`), a batch of
     `conversation.leave_lines` at a time (with a few earlier lines, only to understand them), with the related
     memories already stored next to it; a new memory nearly the same as a stored one is skipped (by meaning:
     `memory.duplicate_similarity`). Sleep tidies long-term memory later.
  2. About the User: the short profile of the user is rewritten when something lasting about them comes up
     (if the friend may update it).
conversation.jsonl stays append-only; state["window_start"] marks the first unprocessed line.
"""
import logging
import re
from pathlib import Path

from core import pipeline
from core.memory import ABOUT, SELF, STOPWORDS
from core.subconscious import emb_key, embed_cpu, embed_prefix
from core.trace import TRACE

log = logging.getLogger("window")
CHUNK = 10                  # closing FriendAlly: what's left is processed in chunks of at least this many lines
CONTEXT = 20                # earlier lines handed along for understanding (a prompt's Leaving entry shows a few)
ABOUT_YOU_WORDS = 250       # a profile longer than this is cut (seven short lines)
MEMORY_WORDS = 150          # a memory longer than this is cut (the step asks for under 150)


def _lines(records, name, user="User"):
    return "\n".join(f"{user if r['role'] == 'user' else name}: {r['text']}" for r in records)


def memory_categories(cfg):
    return [c for c in cfg["memory"]["categories"] if c != SELF]


def read_about_you(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip() if path and Path(path).exists() else ""
    except Exception:
        return ""


def write_about_you(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text.strip() + "\n", encoding="utf-8")


def may_update_about_you(cfg):
    return bool(cfg["memory"].get("update_about_you", True))


async def process_evicted(cfg, llm, memory, convo, state, archive_path, identity="", about_you_path=None, keep=None):
    """Returns number of messages processed. Safe to call often; does nothing if the window isn't full and nothing
    in the Current situation has finished. Lines leave in whole batches of conversation.leave_lines (one or two
    lines at a time made memories without the context to understand them). keep=0 (closing FriendAlly): every line
    not processed yet."""
    records = convo.all()
    keep = int(cfg["conversation"]["recent_turns"]) if keep is None else int(keep)
    start = int(state.get("window_start", state.get("consolidated_upto", 0)))
    start = min(start, len(records))
    end = max(start, len(records) - keep)
    leave = max(1, int(cfg["conversation"].get("leave_lines", 6)))
    if keep > 0:
        end = start + (end - start) // leave * leave    # nothing leaves until a whole batch has
    size = leave if keep > 0 else max(leave, CHUNK)
    finished = "\n".join(f"- {a['text']}" for a in state.get("acts_done") or [] if a.get("text"))
    if end <= start and not finished:
        return 0
    name = cfg["character"]["name"]
    model = cfg["subconscious"]["model"]
    done = 0
    chunks = [(a, records[a:min(a + size, end)]) for a in range(start, end, size)] or [(start, [])]
    user = pipeline.speaker({"about_you": read_about_you(about_you_path)})
    for a, chunk in chunks:
        text = _lines(chunk, name, user)
        before = _lines(records[max(0, a - CONTEXT):a], name, user).splitlines()
        if chunk:
            TRACE("WINDOW", f"{len(chunk)} message(s) leaving the memory window", leaving=text)
        if finished:
            TRACE("WINDOW", "finished in the Current situation", finished=finished)
        about_you = read_about_you(about_you_path)
        existing = await related_memories(cfg, llm, memory, "\n".join(x for x in (finished, text) if x))
        for m in await extract_memories(llm, model, name, text, cfg, identity, about_you, existing, finished, before):
            if is_known(memory, m["memory"]):
                TRACE("LTM-SKIP", "already known", memory=m["memory"])
                continue
            vec, same = await near_duplicate(cfg, llm, memory, m)
            if same:
                TRACE("LTM-SKIP", f"nearly the same as #{same[1]['id']} ({same[0]:.2f})", memory=m["memory"],
                      stored=same[1]["memory"])
                continue
            mid = memory.add(m["category"], m["memory"], m["keywords"], m["category2"], m["emotion"], m["about"])
            if vec is not None:
                memory.store_vectors(emb_key(_embed_model(cfg)), [(mid, vec)])
            TRACE("LTM-ADD", f"#{mid} ({m['about']}) [{m['category']}{', ' + m['category2'] if m['category2'] else ''}]",
                  memory=m["memory"], keywords=m["keywords"], emotion=m["emotion"])
        if finished:
            state.set("acts_done", [])
            finished = ""
        if chunk and about_you_path and may_update_about_you(cfg):
            await update_about_you(llm, model, name, cfg, text, about_you_path, before=before)
        if chunk:
            done += len(chunk)
            state.set("window_start", start + done)       # commit progress chunk by chunk
    return done


def _embed_model(cfg):
    return (cfg.get("recall") or {}).get("embed_model") or ""


async def related_memories(cfg, llm, memory, text, limit=5):
    """Memories already stored that are close to what's being remembered (so the step doesn't repeat them)."""
    emb = _embed_model(cfg)
    if not text.strip():
        return []
    try:
        if emb:
            vec = (await llm.embed(emb, [embed_prefix(emb, "query") + text[-2000:]], cpu=embed_cpu(cfg),
                                   purpose="EMBED-QUERY"))[0]
            low = float(((cfg.get("memory") or {}).get("search") or {}).get("min_similarity", 0.35))
            return [r for s, r in memory.nearest(emb_key(emb), vec, limit) if s >= low + 0.1]
        return memory.search(None, text, limit)[1]
    except Exception as e:
        log.warning("could not look up related memories: %s", e)
        return []


async def near_duplicate(cfg, llm, memory, m):
    """(the new memory's vector, (similarity, row) of a stored memory that says nearly the same, else None)."""
    emb = _embed_model(cfg)
    if not emb:
        return None, None
    try:
        vec = (await llm.embed(emb, [embed_prefix(emb, "doc") + pipeline.card_text(m)], cpu=embed_cpu(cfg),
                               purpose="EMBED-MEMORIES"))[0]
    except Exception as e:
        log.warning("could not fingerprint a new memory: %s", e)
        return None, None
    limit = float((cfg.get("memory") or {}).get("duplicate_similarity", 0.9))
    near = memory.nearest(emb_key(emb), vec, 1)
    return vec, (near[0] if near and near[0][0] >= limit else None)


async def extract_memories(llm, model, name, text, cfg, identity="", about_you="", existing=(), finished="", before=()):
    """Facts worth remembering in what finished and in the lines leaving the memory window, each judged
    crucial or not (asking 'anything crucial?' directly makes small models take the easy 'nothing' exit)."""
    categories = memory_categories(cfg)
    v = {"name": name, "leaving": text, "leaving_before": list(before), "identity": identity.strip(),
         "about_you": about_you,
         "existing": "\n".join(f"- {r['memory']}" for r in existing), "finished": finished,
         "categories": ", ".join(categories)}
    pipeline.remember_values("memories", v)
    out = await llm.json_chat(model, pipeline.render("memories", v), pipeline.answer_schema("memories", cfg),
                              temperature=0.1, max_tokens=1200, purpose="WINDOW-MEMORY")
    result = []
    roles = f"{name} {identity} {about_you} user"
    for f in out.get("facts", [])[:8]:
        mem = " ".join(str(f.get("fact", "")).split()[:MEMORY_WORDS]).strip()
        kws = [str(k).strip() for k in f.get("keywords", []) if str(k).strip()][:6]
        cat2 = f.get("category2") if f.get("category2") in categories and f.get("category2") != f.get("category") else ""
        emo = " ".join(str(f.get("emotion", "")).lower().split()[:2]).strip(" .")
        about = f.get("about") if f.get("about") in ABOUT else "user"
        if re.match(rf"{re.escape(name)}\b", mem):          # "Mog has two cats." is about Mog, whatever was said
            about = "friend"
        elif mem.lower().startswith("the user ") and about == "friend":
            about = "user"
        if f.get("crucial") and mem and f.get("category") in categories and in_roles(mem, roles):
            TRACE("LTM-SKIP", "already in the roles (Identity / About the User)", memory=mem)
        elif f.get("crucial") and mem and f.get("category") in categories:
            result.append({"category": f["category"], "category2": cat2, "memory": mem, "keywords": kws,
                           "about": about,
                           "emotion": "" if emo in ("none", "neutral", "n/a") else emo})
    return result


def _stem(w):
    for end in ("ing", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            return w[:-len(end)]
    return w


def _words(text):
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 2}


def in_roles(fact, roles):
    """A 'memory' that only repeats Identity / About the User ("Mia and Steve are skating partners"): nearly every word
    of it is already there. (The step is told to leave these out, but small models don't always.)"""
    words = _words(fact)
    return bool(words) and len(words - _words(roles)) <= max(0, len(words) // 5)


def is_known(memory, fact):
    """Skip a fact already stored in (nearly) the same words."""
    words = set(re.findall(r"[a-z0-9']+", fact.lower()))
    for r in memory.search(None, fact, 5)[1]:
        other = set(re.findall(r"[a-z0-9']+", r["memory"].lower()))
        if words and len(words & other) / len(words | other) >= 0.75:
            return True
    return False


async def update_about_you(llm, model, name, cfg, text, path, purpose="WINDOW-ABOUT-YOU", before=()):
    """The About the User profile: rewritten only when something lasting and important about the user comes up."""
    earlier, before = list(before), read_about_you(path)
    v = {"name": name, "leaving": text, "leaving_before": earlier, "about_you": before}
    pipeline.remember_values("about_you", v)
    out = await llm.json_chat(model, pipeline.render("about_you", v), pipeline.answer_schema("about_you", cfg),
                              temperature=0.1, max_tokens=350, purpose=purpose)
    after, words = [], 0                          # one line per part of the profile: keep the lines
    for line in str(out.get("about_you", "")).replace("\\n", "\n").splitlines():   # (sometimes written "\n")
        line = " ".join(line.split()[:max(0, ABOUT_YOU_WORDS - words)])
        words += len(line.split())
        if line:
            after.append(line)
    after = "\n".join(after)
    if not any(v.strip(" .").lower() not in ("", "unknown", "not known", "n/a")
               for v in (line.split(":", 1)[-1] for line in after.splitlines())):
        after = ""                                # only the empty form: nothing learned yet
    if before and len(after.split()) < 0.6 * len(before.split()):
        # a much shorter profile means facts were dropped (seen: About the User ended up empty): keep the one we have
        TRACE("ABOUT-YOU", "refused: the new profile dropped too much", before=before, proposed=after)
        return before
    new_words = set(re.findall(r"[a-z0-9']+", after.lower())) - set(re.findall(r"[a-z0-9']+", before.lower()))
    named = pipeline.user_name(after) != "The User" and pipeline.user_name(before) == "The User"
    # small models: "changed" can lie (both ways); learning their name always counts
    if after and after != before and (out.get("changed") or len(new_words) >= 3 or named):
        write_about_you(path, after)
        TRACE("ABOUT-YOU", "updated", before=before, after=after)
        return after
    TRACE("ABOUT-YOU", "unchanged")
    return before


