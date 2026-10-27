"""Sleep: tidy long-term memory with the whole memory store in view.

Memories are written quickly while awake (see forgetting_window.py) without checking the store.
Sleep reviews memories not yet tidied (newest first, `sleep.review_batch` at a time, only those from the
last `sleep.review_hours` hours; 0 = all) and for each one searches related memories and decides:
  keep     - clear, correct, not duplicated
  rewrite  - reword: fewer wasted words, clearer, better keywords/category
  merge    - same fact as a related memory, or new/corrected info about it: one combined memory
             replaces both (newer information wins)
memory_time is not changed by tidying (only conscious recall refreshes it); a merge keeps the more
recent of the two times. Each memory is committed as it's done, so waking up mid-sleep loses nothing.
Afterwards: forgetting (category limits) and compaction of the processed conversation log.
The first sleep after updating to 2.0 also moves a friend's memories over (see migrate_v2).
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timedelta

from core import pipeline
from core.forgetting_window import _stem, may_update_about_you, memory_categories, read_about_you, update_about_you
from core.memory import ABOUT, SELF, STOPWORDS
from core.subconscious import emb_key
from core.trace import TRACE

log = logging.getLogger("sleep")
NEIGHBOURS = 5


def subject_words(mem, name, with_keywords=True):
    words = " ".join([mem["memory"]] + (mem["keywords"] if with_keywords else [])).lower().replace("'s", " ")
    # "ice-cream" is "ice cream", "loves" is "love" (a correct merge was refused as keeping only half)
    words = {w for w in re.findall(r"[a-z0-9']+", words)} - STOPWORDS - {"user", "user's", name.lower(), ""}
    return {_stem(w.strip("'")) for w in words} - {""}


def merge_is_safe(a, b, merged_text, name):
    """A merge must be about one subject and must keep most of what BOTH memories were about."""
    wa, wb = subject_words(a, name, False), subject_words(b, name, False)
    wm = subject_words({"memory": merged_text, "keywords": []}, name, False)
    if not (subject_words(a, name) & subject_words(b, name)):
        return False, "no shared subject"
    cover = min(len(wa & wm) / max(1, len(wa)), len(wb & wm) / max(1, len(wb)))
    return cover >= 0.6, f"merged text keeps only {cover:.0%} of one memory's subject words"


async def tidy_memories(cfg, llm, memory):
    name = cfg["character"]["name"]
    scfg = cfg.get("sleep", {})
    hours = float(scfg.get("review_hours", 2))
    batch = int(scfg.get("review_batch", 10))
    since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="milliseconds") if hours > 0 else None
    categories = memory_categories(cfg)
    report = {"reviewed": 0, "kept": 0, "rewritten": 0, "merged": 0}
    while True:
        todo = memory.unreviewed(since, batch)
        TRACE("SLEEP-TIDY", f"batch of {len(todo)} untidied memories" + (f" from the last {hours:g} h" if since else ""))
        if not todo:
            break
        for m in todo:
            if memory.get(m["id"]) is None:          # merged away earlier in this batch
                continue
            await tidy_one(cfg, llm, memory, m, name, categories, report)
            report["reviewed"] += 1
            await asyncio.sleep(0)                    # let a wake-up cancel us between memories
    return report


WHO = {"user": "the user", "friend": "{assistant_name}'s own life", "someone": "the people and pets in their lives"}


async def tidy_one(cfg, llm, memory, m, name, categories, report):
    query = m["memory"] + " " + " ".join(m["keywords"])
    _, related = memory.search(None, query, NEIGHBOURS + 4, extra_stop=[name], exclude=[m["id"]])
    emb = (cfg.get("recall") or {}).get("embed_model") or ""
    vec = memory.vector(m["id"], emb_key(emb)) if emb else None
    if vec is not None:                   # by meaning too: the same fact in other words shares few words
        near = [r for s, r in memory.nearest(emb_key(emb), vec, NEIGHBOURS, exclude=[m["id"]]) if s >= 0.6]
        related = near + [r for r in related if r["id"] not in {n["id"] for n in near}]
    related = [r for r in related if r["category"] != SELF][:NEIGHBOURS]
    listing = "\n".join(f"{i + 1}. (saved {r['made_on'][:16]}, {r['category']}) {r['memory']}  "
                        f"keywords: {', '.join(r['keywords'])}" for i, r in enumerate(related)) or "(none found)"
    v = {"name": name, "about": WHO.get(m.get("about"), "the user").replace("{assistant_name}", name),
         "saved": m["made_on"][:16], "category": m["category"], "memory": m["memory"],
         "keywords": ", ".join(m["keywords"]), "related": listing, "n_related": len(related),
         "wording": f"in the third person with names ('The user ...', '{name} ...', 'The user's sister (her name) ...'), "}
    pipeline.remember_values("tidy", v)
    if m["category"] not in categories:
        categories = categories + [m["category"]]
    schema = pipeline.answer_schema("tidy", cfg, v)
    out = await llm.json_chat(cfg["sleep"]["model"], pipeline.render("tidy", v), schema, temperature=0.1,
                              max_tokens=300, purpose="SLEEP-REVIEW")
    action = out.get("action", "keep")
    text = " ".join(str(out.get("memory", "")).split()[:150]).strip() or m["memory"]
    kws = [str(k).strip() for k in out.get("keywords", []) if str(k).strip()][:6] or m["keywords"]
    cat = out.get("category") if out.get("category") in categories else m["category"]
    k = int(out.get("merge_with", 0) or 0)
    if action == "merge" and 1 <= k <= len(related):
        ok, why = merge_is_safe(m, related[k - 1], text, name)
        if not ok:
            TRACE("SLEEP-GUARD", f"refused merge of #{m['id']} into #{related[k - 1]['id']}: {why}",
                  memories=[m["memory"], related[k - 1]["memory"]], proposed=text)
            action = "keep"
    if action == "merge" and 1 <= k <= len(related):
        target = related[k - 1]
        newest = max(target["memory_time"], m["memory_time"])
        memory.rewrite(target["id"], text, kws, cat, memory_time=newest, made_on=max(target["made_on"], m["made_on"]))
        memory.delete(m["id"])
        report["merged"] += 1
        TRACE("SLEEP-MERGE", f"#{m['id']} merged into #{target['id']}",
              before=[f"#{m['id']} {m['memory']}", f"#{target['id']} {target['memory']}"],
              after=f"#{target['id']} [{cat}] {text}  keywords: {kws}")
    elif action in ("rewrite", "merge") and (text != m["memory"] or kws != m["keywords"] or cat != m["category"]):
        memory.rewrite(m["id"], text, kws, cat)
        report["rewritten"] += 1
        TRACE("SLEEP-REWRITE", f"#{m['id']}", before=f"[{m['category']}] {m['memory']}  keywords: {m['keywords']}",
              after=f"[{cat}] {text}  keywords: {kws}")
    else:
        memory.mark_reviewed(m["id"])
        report["kept"] += 1
        TRACE("SLEEP-KEEP", f"#{m['id']}", memory=m["memory"])


async def migrate_v2(cfg, llm, memory, state, about_you_path):
    """Once, on the first sleep after updating to 2.0: what the friend said about their own life ("I have a flat
    above a bakery", the old 'self' memories) becomes ordinary memories about the friend, in the third person; and
    About the User is written from what's remembered about the user."""
    if state.get("v2_migrated"):
        return {}
    name = cfg["character"]["name"]
    categories = memory_categories(cfg)
    out = {"own_life": 0, "about_you": False}
    while True:
        todo = memory.latest(SELF, 15)
        if not todo:
            break
        listing = "\n".join(f"{i + 1}. {m['memory']}" for i, m in enumerate(todo))
        ans = await llm.json_chat(cfg["sleep"]["model"], [
            {"role": "system", "content": f"You rewrite {name}'s memories from the first person into the third "
                                          f"person. Be precise and brief."},
            {"role": "user", "content": f"{name} said these things about their own life ('I' and 'my' mean "
                                        f"{name}):\n{listing}\n\nFor each one, in the same order: first_person = the "
                                        f"sentence as it is; third_person = the same fact told about {name}, using "
                                        f"the name instead of I / my / me, keeping every detail (e.g. \"I have a "
                                        f"little sister.\" -> \"{name} has a little sister.\", \"My cat is "
                                        f"grey.\" -> \"{name}'s cat is grey.\"); category: one of "
                                        f"{', '.join(categories)}."}],
            {"type": "object", "required": ["memories"], "properties": {"memories": {
                "type": "array", "items": {"type": "object", "required": ["first_person", "third_person", "category"],
                                           "properties": {"first_person": {"type": "string"},
                                                          "third_person": {"type": "string"},
                                                          "category": {"type": "string", "enum": categories}}}}}},
            temperature=0.1, max_tokens=120 * len(todo), purpose="SLEEP-MIGRATE")
        new = ans.get("memories") or []
        for i, m in enumerate(todo):
            n = new[i] if i < len(new) else {}
            text = " ".join(str(n.get("third_person", "")).split()[:50]).strip()
            if not text or name.lower() not in text.lower():           # couldn't rewrite: keep it, just re-label it
                text = m["memory"]
            cat = n.get("category") if n.get("category") in categories else (categories[0] if categories else "concept")
            memory.rewrite(m["id"], text, m["keywords"], cat, about="friend")
            TRACE("SLEEP-MIGRATE", f"#{m['id']} about {name}", before=m["memory"], after=f"[{cat}] {text}")
            out["own_life"] += 1
        await asyncio.sleep(0)
    if about_you_path and may_update_about_you(cfg) and not read_about_you(about_you_path):
        known = [m for m in memory.all() if m.get("about", "user") == "user"][:60]
        if known:
            text = "\n".join(f"- {m['memory']}" for m in known)
            out["about_you"] = bool(await update_about_you(llm, cfg["subconscious"]["model"], name, cfg, text,
                                                           about_you_path, purpose="SLEEP-ABOUT-YOU"))
    state.set("v2_migrated", True)
    TRACE("SLEEP-MIGRATE", "done", report=out)
    return out


async def sleep_maintenance(cfg, llm, memory, convo, state, archive_path, about_you_path=None):
    TRACE("SLEEP", "starting memory tidy-up")
    try:
        migrated = await migrate_v2(cfg, llm, memory, state, about_you_path)
    except asyncio.CancelledError:
        raise
    except Exception as e:                       # tried again next sleep; tidying still happens
        log.warning("moving memories over to 2.0 failed: %s", e)
        migrated = {"failed": str(e)}
    report = await tidy_memories(cfg, llm, memory)
    if migrated:
        report["migrated"] = migrated

    forgotten = memory.enforce_limits(cfg["memory"]["categories"])
    report["forgotten"] = len(forgotten)
    if forgotten:
        TRACE("SLEEP-FORGET", f"{len(forgotten)} oldest memories forgotten (over category limits)",
              forgotten=forgotten)

    # Compact the log: lines already processed out of the window move to the raw archive.
    start = int(state.get("window_start", 0))
    if start > 0:
        records = convo.all()
        with open(str(archive_path).replace("archive.jsonl", "conversation_archive.jsonl"), "a",
                  encoding="utf-8") as f:
            for r in records[:start]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        convo.rewrite(records[start:])
        state.set("window_start", 0)
        report["archived_lines"] = start
    TRACE("SLEEP", "done", report=report)
    log.info("sleep: %s", report)
    return report
