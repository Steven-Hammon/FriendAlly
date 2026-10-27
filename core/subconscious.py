"""The subconscious: fast decisions while the user is still talking (emotion, what to recall).

Every call returns choices from configured lists, numbers or short text, enforced with an Ollama JSON schema.
Runs speculatively on partial transcripts (emotion only); recall runs once, on the final words. The words of
every step come from the Prompt Builder (core/pipeline.py). Recalling a memory:
  1. Imagine (its own request, nothing else with it): what a memory would be about ("The user has a sister."), a
     guess at the answer ("The user's sister is called Maya."), the subject, search words, and whether the user asks
     about the past. Off ("Imagine what to look for" unticked): the user's own words are used instead.
  2. Search all memories: by meaning (the embedding model, closest to the "about" thought) and by words. Tested
     on 10,000 memories: ~4 ms to search, ~46 ms to embed the query on the processor.
  3. Judge: scores what was found; the best real memories above the recall threshold go into the conversation.
     If none pass, the guess is scored on its own and, if it passes, goes in labelled as imagined.
Then the Current situation and the final emotion, each its own request (asked together, each did worse).
"""
import asyncio
import logging
import re
import time

from core import pipeline, situation
from core.memory import SELF
from core.trace import TRACE

log = logging.getLogger("subconscious")
QUERY_WORDS = 100          # default: the search also uses the last N words the user said this turn
SEARCH_DEFAULTS = {"smart": True, "keywords": 4, "user_words": QUERY_WORDS, "by_meaning": 4,
                   "min_similarity": 0.35}
# Without smart search: "do you remember", "what's my...", "where did I..." = asking about the past.
ASKS = re.compile(r"\b(remember|recall|forgot|forget|what('?s| is| was) my|where did i|when did i|who is my|"
                  r"what did i|did i tell you|do you know my)\b", re.I)


def newer_bonus(cands, bonus):
    """Memory > Newer memory bonus: the newest memory (by the date it was made) gets all of it, the oldest none, in
    equal steps between, so a correction wins over the memory it corrects. Made at the same time = the same bonus
    (one memory alone, or all made together: none)."""
    when = [str(c.get("made_on") or "")[:19] for c in cands]
    days = sorted(set(when))
    if bonus <= 0 or len(days) < 2:
        return [0.0] * len(cands)
    return [bonus * days.index(w) / (len(days) - 1) for w in when]


def search_settings(cfg):
    return {**SEARCH_DEFAULTS, **((cfg.get("memory") or {}).get("search") or {})}


def overlap(earlier, final):
    """Share of the final words that were already there earlier (0..1)."""
    a, b = set(earlier.lower().split()), final.lower().split()
    return sum(w in a for w in b) / max(1, len(b))


def emb_key(model):
    """Stored with each memory's fingerprint: the model + the card format (a new format = fingerprint again)."""
    return f"{model}#{pipeline.card_id()}"


def recall_model(cfg):
    """The model for memory search and scoring: its own choice, or the subconscious model."""
    return (cfg.get("recall") or {}).get("model") or cfg["subconscious"]["model"]


def embed_cpu(cfg):
    return (cfg.get("recall") or {}).get("embed_device", "cpu") != "gpu"


def embed_prefix(model, kind):
    """Task prefixes the embedding models were trained with (tested: embeddinggemma finds more with them)."""
    if "embeddinggemma" in model:
        return "task: search result | query: " if kind == "query" else "title: none | text: "
    if "nomic" in model:
        return "search_query: " if kind == "query" else "search_document: "
    return ""


def emotion_text(e):
    """"moderately happy", or just "happy" (neutral, or no strength list: emotions can be phrases on their own)."""
    if e["emotion"] == "neutral" or not e.get("intensity"):
        return e["emotion"]
    return f"{e['intensity']} {e['emotion']}"


class Subconscious:
    def __init__(self, get_cfg, llm, memory, state, roles=None):
        self.get_cfg, self.llm, self.memory, self.state = get_cfg, llm, memory, state
        self.roles = roles or (lambda: ("", ""))     # (identity, About the User): for the Current situation
        cfg = get_cfg()
        strengths = list(cfg["emotion"].get("intensity") or [])
        self.emotion = state.get("emotion") or {"emotion": cfg["emotion"]["default"],
                                                "intensity": strengths[0] if strengths else ""}
        self.busy = False
        self.reset_utterance()

    def reset_utterance(self):
        """A new user turn: forget the previous turn's partial results."""
        self.last_text = ""
        self.proposed = dict(self.emotion)
        self.live_feeling = False          # a feeling found in what they're saying now (kept until the end)
        self.pending_emotion = None        # a different feeling seen once (it has to come back to count)
        self.category = "none"            # for the inside panel: what memory search looked for
        self.about_past = False
        self.search = {"topic": "", "subject": "", "categories": [], "keywords": []}
        self.search_text = ""             # what the user had said when self.search was worked out
        self.last_recalled = [m for m in getattr(self, "recalled", []) if not m.get("guess")]
        self.candidates, self.scores, self.recalled = [], [], []
        self.last_ms = 0

    # ---- one speculative pass -------------------------------------------------
    async def update(self, text, recent, why="partial"):
        """While the user talks ("partial"): only the emotion (quick; it drives their reaction videos). At the end of
        the turn ("final"): emotion + imagining what to look for in one call, then search and scoring. (Running the
        whole recall on every partial transcript queued ~2 s calls in Ollama and delayed the reply.)"""
        text = text.strip()
        if self.busy or not text or text == self.last_text:
            return
        self.busy = True
        t0 = time.perf_counter()
        try:
            cfg = self.get_cfg()
            if why != "final":
                await self._classify(cfg, text, recent, why)
                return
            # 1. the imagined thought, on its own: asked together with anything that shows the Current situation
            # (the situation itself until 2.7.8, or the emotion step, which shows it too) it took up what the
            # situation said ("The user is sitting on the couch talking to Poppy", the last topic again) and
            # recall fell from 14-17 to 8-12 of 30 in the recall test
            self.search = {"topic": "", "subject": "", "categories": [], "keywords": []}   # never last turn's
            self.about_past = bool(ASKS.search(text))
            if search_settings(cfg)["smart"]:
                try:
                    await self._what_to_look_for(cfg, text, recent, why)
                except Exception as e:
                    log.warning("imagining what to look for failed: %s", e)
                    TRACE("SUBCONSCIOUS", f"Imagine FAILED: {e}")
            await self._recall(cfg, text, why)
            # 2. the Current situation, then the final emotion. Tried in 2.7.9 and left out: the situation after
            # your friend speaks (a quick answer waited for it while memory making ran too, and the turn ran out of
            # time: no Judge, no final emotion)
            # One after the other, each on its own: together, the situation missed changes ("we're at the creek now",
            # "goodnight" kept "flipping pancakes"); apart it costs ~0.15 s more (1.27 + 0.40 s vs 1.53 s). The
            # situation first, so the final emotion sees what just changed.
            for label, request, tokens in (("SUB-SITUATION", self._situation_request, 260),
                                           ("SUB-CLASSIFY", lambda c, t, r: self._emotion_request(c, t, r, why), 40)):
                try:
                    await self._ask(cfg["subconscious"]["model"], [request(cfg, text, recent)], why, label, tokens)
                except Exception as e:
                    log.warning("%s failed: %s", label, e)
                    TRACE("SUBCONSCIOUS", f"{label} FAILED: {e}")
            self.last_text = text
        except Exception as e:
            log.warning("subconscious update failed: %s", e)
            TRACE("SUBCONSCIOUS", f"FAILED: {e}")
        finally:
            self.busy = False
            self.last_ms = int((time.perf_counter() - t0) * 1000)

    # Each step is a request (system, user message, JSON properties) plus a function that takes the answer. The
    # words come from the Prompt Builder (core/pipeline.py); the answer format is FriendAlly's.
    def values(self, cfg, text, recent):
        """The information the steps of this turn can use (see pipeline.live_value)."""
        st = search_settings(cfg)
        identity, about_you = self.roles()
        return {"name": cfg["character"]["name"], "said": text, "recent": list(recent),
                "identity": identity, "about_you": about_you,
                "emotion": emotion_text(self.proposed), "strengths": list(cfg["emotion"].get("intensity") or []),
                "emotions": list(cfg["emotion"]["available"]),
                "situation": situation.text(self.state),
                "memories_last": list(self.last_recalled), "max_keywords": max(1, int(st["keywords"])),
                "max_sentences": cfg["conversation"]["maximum_sentences"]}

    def _request(self, step, v):
        pipeline.remember_values(step, v)
        return pipeline.as_request(pipeline.render(step, v))

    def _emotion_request(self, cfg, text, recent, why="partial"):
        emotions = list(cfg["emotion"]["available"])
        intensities = list(cfg["emotion"].get("intensity") or [])     # may be empty: emotions on their own
        props = pipeline.answer_schema("emotion", cfg)["properties"]
        system, prompt = self._request("emotion", self.values(cfg, text, recent))

        neutral = {cfg["emotion"].get("default", "neutral"), "neutral"}

        def take(out):
            if out.get("emotion") in emotions and (not intensities or out.get("intensity") in intensities):
                if why != "final" and out["emotion"] in neutral and self.live_feeling:
                    return              # while they're still talking / typing, a feeling doesn't drop to neutral
                if why != "final" and self.live_feeling and out["emotion"] != self.proposed.get("emotion"):
                    # steady: a change of feeling has to come back twice in a row (mixed words made it flip
                    # happy / sad every half second)
                    if self.pending_emotion != out["emotion"]:
                        self.pending_emotion = out["emotion"]
                        return
                self.pending_emotion = None
                self.live_feeling = out["emotion"] not in neutral
                self.proposed = {"emotion": out["emotion"], "intensity": out.get("intensity", "") if intensities else ""}
        return system, prompt, props, take

    def _search_request(self, cfg, text, recent):
        """Step 2, Imagine: the instant thought - what it's about (searched for by meaning) and a guess."""
        n_kw = max(1, int(search_settings(cfg)["keywords"]))
        props = pipeline.answer_schema("imagine", cfg)["properties"]
        system, prompt = self._request("imagine", self.values(cfg, text, recent))

        def take(out):
            kws = list(dict.fromkeys(" ".join(str(k).split()) for k in out.get("keywords", []) if str(k).strip()))[:n_kw]
            clean = lambda s, n: " ".join(str(out.get(s, "")).replace("*", "").split())[:n]
            self.search = {"topic": clean("about", 300), "guess": clean("guess", 300),
                           "subject": clean("subject", 80), "categories": [], "keywords": kws}
            self.search_text = text
            self.about_past = bool(out.get("asks_to_remember"))
        return system, prompt, props, take

    def _situation_request(self, cfg, text, recent):
        """The Current situation: what just finished, what each of them is doing now, what's planned."""
        v = self.values(cfg, text, recent)
        props = pipeline.answer_schema("situation", cfg)["properties"]
        system, prompt = self._request("situation", v)

        def take(out):
            before = situation.text(self.state)
            finished = situation.take(self.state, out)
            TRACE("SITUATION", "changed" if situation.text(self.state) != before else "no change",
                  situation=situation.text(self.state), finished=finished or None)
        return system, prompt, props, take

    async def _ask(self, model, requests, why, label, max_tokens):
        """One JSON call for one or more requests (their prompts one after the other, one combined answer)."""
        system = "\n".join(r[0] for r in requests)
        user = "\n\n---\n\n".join(r[1] for r in requests)
        props = {k: v for r in requests for k, v in r[2].items()}
        schema = {"type": "object", "required": list(props), "properties": props}
        out = await self.llm.json_chat(model, [{"role": "system", "content": system},
                                               {"role": "user", "content": user}], schema, max_tokens=max_tokens,
                                       purpose=f"{label} ({why})")
        for r in requests:
            r[3](out)

    async def _classify(self, cfg, text, recent, why):
        await self._ask(cfg["subconscious"]["model"], [self._emotion_request(cfg, text, recent, why)], why,
                        "SUB-CLASSIFY", 40)

    async def _what_to_look_for(self, cfg, text, recent, why):
        await self._ask(recall_model(cfg), [self._search_request(cfg, text, recent)], why, "SUB-SEARCH", 160)

    async def _recall(self, cfg, text, why):
        """Steps 3 and 4: find candidates (by meaning with the 'about' thought, and by words), then the Judge scores
        them together with the guess. The program keeps the best real memories; if none pass, the guess if it
        passes itself (labelled as imagined)."""
        mcfg = cfg["memory"]
        name = cfg["character"]["name"]
        st = search_settings(cfg)
        k = int(mcfg["candidate_count"])
        q = self.search
        user_words = " ".join(text.split()[-int(st["user_words"]):]) if int(st["user_words"]) > 0 else ""
        query_text = " ".join(q["keywords"] + ([user_words] if user_words else [])) or text
        self.category = q["topic"] or "what was said"
        cands, searches = [], {}

        def add(rows):
            for r in rows:
                if r["id"] not in {c["id"] for c in cands}:
                    cands.append(r)

        # by words, over every memory (searching all of them takes well under a millisecond, even 10,000)
        fq, rows = self.memory.search(None, query_text, k, extra_stop=[name])
        searches["WORDS"] = {"fts_query": fq, "hits": [f"#{r['id']} [{r['category']}] {r['memory']}" for r in rows]}
        add(rows)
        # by meaning: the memories closest to the 'about' thought (or what was said)
        emb = (cfg.get("recall") or {}).get("embed_model") or ""
        if emb and int(st["by_meaning"]) > 0:
            try:
                await self._embed_missing(cfg, emb)
                vec = (await self.llm.embed(emb, [embed_prefix(emb, "query") + (q["topic"] or text)],
                                            cpu=embed_cpu(cfg), purpose="EMBED-QUERY"))[0]
                near = [(s_, r) for s_, r in self.memory.nearest(emb_key(emb), vec, int(st["by_meaning"]))
                        if s_ >= float(st["min_similarity"])]
                searches["MEANING"] = {"model": emb, "hits": [f"{s_:.2f} #{r['id']} [{r['category']}] {r['memory']}"
                                                               for s_, r in near]}
                add([r for _, r in near])
            except Exception as e:
                searches["MEANING"] = {"model": emb, "error": str(e)}
                log.warning("memory search by meaning failed (%s): %s", emb, e)
        cands = cands[:k + int(st["by_meaning"])]
        guess = {"id": None, "memory": q["guess"], "guess": True, "category": "", "keywords": []} if q.get("guess") else None
        TRACE("MEMORY-SEARCH", f"{len(q['keywords'])} search word(s), {len(cands)} candidate(s), "
              f"{'a guess' if q.get('guess') else 'no guess'}", about=q["topic"], keywords=q["keywords"],
              guess=q.get("guess"), query_text=query_text, searches=searches)
        if not cands and not guess:
            self.candidates, self.scores, self.recalled = [], [], []
            return
        # Real memories are judged first, on their own: scored next to a guess, a small model treats them as
        # rivals and picks the guess (it answers the question directly). The guess is judged only if no real
        # memory passes.
        thr, top = float(mcfg["recall_confidence_threshold"]), int(mcfg["max_recalled_memories"])
        judged_by = await self._judge(cfg, name, text, q, cands, why) if cands else []
        bonus = newer_bonus(cands, float(mcfg.get("newer_bonus", 0.08) or 0))
        scores = [s_ + b for s_, b in zip(judged_by, bonus)]       # not capped at 1: it only orders and passes
        ranked = sorted(zip(cands, scores), key=lambda cs: cs[1], reverse=True)
        real = [c for c, s_ in ranked if s_ >= thr][:top]
        judged, all_scores = list(cands), list(scores)
        parts = {id(c): (j, b) for c, j, b in zip(cands, judged_by, bonus)}
        if not real and guess:
            g = (await self._judge(cfg, name, text, q, [guess], why))[0]
            ranked.append((guess, g))
            judged.append(guess)
            all_scores.append(g)
        imagined = [c for c, s_ in ranked if s_ >= thr and c.get("guess")]
        self.candidates, self.scores = judged, all_scores
        self.recalled = real or imagined[:1]                # a guess only when no real memory is relevant
        # Normal program logic applies the personality settings — not another LLM.
        TRACE("MEMORY-RECALL", f"threshold {thr}, max {top} -> {len(real)} real"
              + (", the guess" if not real and imagined else ""),
              scored=[f"{s_:.2f}" + (f" (Judge {parts[id(c)][0]:.2f} + newer {parts[id(c)][1]:.2f})"
                                    if parts.get(id(c), (0, 0))[1] else "") +
                      f" {'PASS' if c in self.recalled else 'drop'}  "
                      f"{'(guess)' if c.get('guess') else '#' + str(c['id'])} {c['memory']}" for c, s_ in ranked])

    async def _judge(self, cfg, name, text, q, items, why):
        """Step 4 (Judge): a score 0-1 for each item."""
        v = {"name": name, "said": text, "thought": {"about": q["topic"], "guess": q.get("guess", ""),
                                                      "subject": q.get("subject") or "(see what the user is saying)"},
             "found": [{"memory": c["memory"], "made_on": c.get("made_on")} for c in items],
             "emotion": emotion_text(self.proposed)}
        pipeline.remember_values("judge", v)
        out = await self.llm.json_chat(recall_model(cfg), pipeline.render("judge", v),
                                       pipeline.answer_schema("judge", cfg, v), max_tokens=12 * len(items) + 20,
                                       purpose=f"SUB-SCORE ({why})")
        scores = []
        for i in range(len(items)):
            try:
                scores.append(max(0.0, min(1.0, float(out.get(f"m{i + 1}", 0) or 0))))
            except (TypeError, ValueError):
                scores.append(0.0)
        return scores

    async def backfill(self):
        """Embed every memory that has no vector from the current embedding model (after loading a friend or
        choosing another model), a batch at a time, without holding anything up."""
        cfg = self.get_cfg()
        emb = (cfg.get("recall") or {}).get("embed_model") or ""
        if not emb:
            return
        try:
            while self.memory.missing_vectors(emb_key(emb), 1):
                await self._embed_missing(cfg, emb)
                await asyncio.sleep(0.2)
        except Exception as e:
            log.warning("could not embed memories with %s: %s", emb, e)

    async def _embed_missing(self, cfg, model, batch=64):
        """Embed memories that don't have a vector from this model yet (new, reworded, or a new model)."""
        todo = self.memory.missing_vectors(emb_key(model), batch)
        if todo:
            vecs = await self.llm.embed(model, [embed_prefix(model, "doc") + pipeline.card_text(m) for m in todo],
                                        cpu=embed_cpu(cfg), purpose="EMBED-MEMORIES")
            self.memory.store_vectors(emb_key(model), [(m["id"], v) for m, v in zip(todo, vecs)])

    # ---- end of the user's turn ------------------------------------------------
    async def finalize(self, text, recent, timeout=6.0):
        """The end of the user's turn: wait for a running emotion pass, then the full pass on the final words."""
        deadline = time.monotonic() + timeout
        while self.busy and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        self.last_text = ""                               # partial passes only did the emotion: always recall now
        reused = False
        if time.monotonic() < deadline:
            try:
                await asyncio.wait_for(self.update(text, recent, why="final"), deadline - time.monotonic())
            except asyncio.TimeoutError:
                TRACE("SUBCONSCIOUS", "final pass timed out; using what was found so far")
        before = emotion_text(self.emotion)
        self.emotion = dict(self.proposed)
        self.state.set("emotion", self.emotion)
        TRACE("SUB-FINAL", f"{before} -> {emotion_text(self.emotion)}; {len(self.recalled)} memory(ies) "
                           f"to conscious context" + (" (reused partial result)" if reused else ""),
              recalled=[m["memory"] for m in self.recalled])
        return self.emotion, list(self.recalled)
