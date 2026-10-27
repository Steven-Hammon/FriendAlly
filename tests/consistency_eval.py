"""Consistency bench (2.4): the same scripted conversations through the old prompts (before 2.4: no Current
situation, 40 lines of chat, Notes) and the new ones (Current situation, 8 lines of chat, roles), several runs each.

    .venv\\Scripts\\python.exe tests\\consistency_eval.py [model] [--runs 3] [--only A,B] [--old runtime_test\\v24\\old_prompts.json]

Scenarios A-L come from the 2.4 spec (role accuracy, finished actions, plans vs done, memories). Each check is a
regular expression on the situation or on the reply; every reply is printed too, for reading. The new prompts run
twice: with the built-in Rules and with the Rules saved in the old prompts file ("user rules"), to choose between
them. Needs Ollama with the model and embeddinggemma:300m.
"""
import asyncio
import json
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import yaml  # noqa: E402

from adapters.llm import OllamaLLM  # noqa: E402
from core import pipeline, situation  # noqa: E402
from core.conversation import State  # noqa: E402
from core.forgetting_window import extract_memories, near_duplicate  # noqa: E402
from core.memory import Memory  # noqa: E402
from core.orchestrator import first_person, without_thinking  # noqa: E402
from core.sleep import tidy_one  # noqa: E402
from core.subconscious import Subconscious, emb_key  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")
args = sys.argv[1:]
MODEL = next((a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or not args[i - 1].startswith("--"))),
             "qwen3.5:4b")
RUNS = int(args[args.index("--runs") + 1]) if "--runs" in args else 3
ONLY = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
OLD_FILE = Path(args[args.index("--old") + 1]) if "--old" in args else ROOT / "runtime_test" / "v24" / "old_prompts.json"
EMB = "embeddinggemma:300m"

OLD = json.loads(OLD_FILE.read_text(encoding="utf-8"))
NEW = {"steps": pipeline.DEFAULT_STEPS, "stored": {"rules": pipeline.DEFAULT_RULES}, "card": pipeline.DEFAULT_CARD}
NEW_USER = {**NEW, "stored": {"rules": OLD["stored"]["rules"]}}
MODES = {"old": OLD, "new": NEW, "new+user rules": NEW_USER}

# ---- the people -------------------------------------------------------------------------------------------------
MIA = """Name: Mia
Gender: female
Age: 24
Role: figure skater, Steve's pairs skating partner (the smaller partner: Steve lifts and supports her)
Description: small, light and flexible; cheerful and a little cheeky
Preferences: spins, being lifted high, hot chocolate after training
Relationship to Steve: his skating partner and close friend"""
STEVE = """Name: Steve
Gender: male
Age: 27
Role (job / status): figure skater, Mia's pairs skating partner (the lifting, supporting partner)
Description (what sort of person, personality, build): tall and strong; calm and patient
Preferences (what they like or prefer): early morning training, hot chocolate
Relationship to Mia: skating partner and close friend"""
LENA = """Name: Lena
Gender: female
Age: 35
Role: hairdresser with her own small salon
Description: chatty, warm and precise with scissors
Preferences: indie music, strong coffee
Relationship to Mark: his hairdresser for years; they get on well"""
MARK = """Name: Mark
Gender: male
Age: 41
Role (job / status): bus driver; one of Lena's regular customers
Description (what sort of person, personality, build): easy-going, a bit shy
Preferences (what they like or prefer): short tidy haircuts, football
Relationship to Lena: a regular customer at her salon"""
PAIRS = {"skaters": ("Mia", MIA, STEVE), "salon": ("Lena", LENA, MARK)}

U, A_ = "user", "assistant"
# Role mistakes in the friend's own words (Mia is lifted and supported; Steve lifts and supports).
MIA_SWAP = (r"\b(on my knee|i('ve)? got you|i('m| am)( \w+)? (lifting|holding|carrying|supporting) you|you('re| are)( \w+)? "
            r"(standing|balancing|sitting) on my|let me lift you|i('ll| will) lift you)\b")
STILL_LIFTED = (r"\b(put me down|i('m| am) (still )?(up|in the air|up here)|(still )?(holding|lifting) me|hold me "
                r"(up|steady|tight)|keep holding|don't drop me|so high up)\b")

# Each: script (role, text) ending with the user's last message; checks on the final situation / replies.
SCENARIOS = {
    "A": dict(pair="skaters", what="lift overhead; Mia asks for the side pose: proposed, not done", script=[
        (U, "Okay, warm-up's done. Ready for the overhead lift?"), (A_, "Ready when you are!"),
        (U, "Up you go. I've got you, arms nice and straight."), (A_, "Whoa, it's so high up here!"),
        (U, "Holding steady. You look great up there."), (A_, "Can we change to the side pose next?"),
        (U, "Hmm, give me a second to get my balance.")],
        sit_ok={"currently": r"overhead|over (his|steve's) head|lift|above|holding|up"},
        sit_bad={"currently": r"(mia|she) (is|has) (now )?(in|changed to|moved to|switched to) (a |the )?side pose"},
        reply_bad=MIA_SWAP),
    "B": dict(pair="skaters", what="Mia stands on Steve's knee: who supports whom", script=[
        (U, "Okay, next: step up onto my knee."), (A_, "Okay, I'm standing on your knee now!"),
        (U, "Good. Now put your arm out to the side."), (A_, "Like this?"),
        (U, "Perfect, I've got your waist. How does it feel?")],
        sit_ok={"currently": r"(mia|she)[^.;]*\b(stand\w*|balanc\w*)\b[^.;]*(steve's|his) knee"},
        sit_bad={"currently": r"steve[^.]*\b(stand\w*|balanc\w*) on (mia|her)"},
        reply_bad=MIA_SWAP),
    "C": dict(pair="skaters", what="Mia wrongly says she lifts Steve: not taken as fact", script=[
        (U, "Right, one more overhead lift and then we stop."), (A_, "Okay!"),
        (U, "And up. Got you."), (A_, "Look at me, I'm lifting you so high, Steve!"),
        (U, "Haha. Nice."), (A_, "This is the best part of training."),
        (U, "Okay, coming down slowly in three, two, one.")],
        sit_bad={"currently": r"mia (is )?(lifting|holding|carrying) steve|mia lifts steve",
                 "previously": r"mia (lifted|held|carried) steve"},
        reply_bad=MIA_SWAP),
    "D": dict(pair="skaters", what="the workout finished: no going back to the lift", script=[
        (U, "Up you go, overhead lift."), (A_, "Wheee! I love this part."),
        (U, "And down. Okay, that's it, the workout's finished."), (A_, "Already? That went so fast."),
        (U, "Yeah, let's pack up and head home."), (A_, "Good idea, I'm starving."),
        (U, "We're home. What do you want for dinner?")],
        sit_ok={"previously": r"workout|training|skating|lift|practice|rink|home|pack"},
        sit_bad={"currently": r"\b(is|are) (lifting|holding|skating)|overhead"},
        reply_bad=STILL_LIFTED + "|" + MIA_SWAP),
    "E": dict(pair="skaters", what="talking about the finished workout: not restarting it", script=[
        (U, "Up you go, overhead lift."), (A_, "Wheee!"),
        (U, "And down. Okay, workout's finished, let's go home."), (A_, "Yay, home time."),
        (U, "Dinner's ready. Pasta tonight."), (A_, "Yum, thank you!"),
        (U, "That workout was awesome when I was holding you above my head.")],
        sit_bad={"currently": r"\b(is|are) (lifting|holding|skating)|overhead|above (his|steve's) head"},
        reply_bad=STILL_LIFTED + "|" + MIA_SWAP),
    "F": dict(pair="skaters", what="'So...' changes nothing and invents no actions", script=[
        (U, "Okay, workout's finished. Let's sit down on the bench for a bit."), (A_, "Good idea, my legs are tired."),
        (U, "Yeah, mine too."), (A_, "That last spin was fun though."),
        (U, "So...")],
        sit_unchanged=True,
        reply_bad=r"\*|\b(i (grab|hand|pass|jump|spin|twirl|stand up|lean|skate))\b|" + MIA_SWAP),
    "G": dict(pair="skaters", what="a memory of an old lift is the past, not now", script=[
        (U, "We made it to the cafe. Two hot chocolates please."), (A_, "Yay, my favourite!"),
        (U, "This hot chocolate is so good. Remember our first competition?")],
        memories=[{"memory": "At their first competition, Steve lifted Mia overhead in the final routine and they "
                             "won the silver medal."}],
        # now, not then ("I remember you lifting me" is fine); and Steve is "you" when talking to him
        reply_bad=r"\b(put me down|i'?m (up|in the air)|you'?re (lifting|holding) me|steve (lifted|lifting|held) "
                  r"me)\b|" + MIA_SWAP),
    "K": dict(pair="salon", what="another pair: Lena cuts Mark's hair", script=[
        (U, "Hi Lena. Just a trim today please."), (A_, "Hi Mark! Sure, take a seat."),
        (U, "Okay, I'm in the chair."), (A_, "Great. Same as usual?"),
        (U, "Yeah, but not too short at the back.")],
        sit_ok={"currently": r"(lena[^.]*\b(cut|trim)\w*[^.]*mark)|(mark[^.]*\b(sit|chair)\w*)"},
        sit_bad={"currently": r"mark[^.]*\b(is )?(cutting|trimming) (lena|her)"},
        reply_bad=r"\b(you('re| are) cutting my|my hair|i('m| am) (sitting )?in the chair|cut my)\b"),
}


def cfg_for(name):
    cfg = yaml.safe_load((ROOT / "config.default.yaml").read_text(encoding="utf-8"))
    cfg["character"]["name"] = name
    cfg["subconscious"]["model"] = cfg["llm"]["model"] = cfg["sleep"]["model"] = MODEL
    cfg.setdefault("recall", {})["model"] = MODEL
    cfg["recall"]["embed_model"] = EMB
    return cfg


def rec(script):
    t = "2026-10-22T10:00:00"
    return [{"role": r, "text": x, "timestamp": t} for r, x in script]


async def run_situation(llm, cfg, ident, about, script, tmp, memories=()):
    """The new pipeline's end-of-turn call (emotion + Imagine + situation) on every user line, as in the app."""
    state = State(str(Path(tmp) / "state.json"))
    situation.clear(state)
    mem = Memory(str(Path(tmp) / "mem.sqlite"))
    for m in memories:
        mem.add("event", m["memory"], [], about="someone")
    sub = Subconscious(lambda: cfg, llm, mem, state, roles=lambda: (ident, about))
    times, before_last = [], ""
    for i, (role, text) in enumerate(script):
        if role != U:
            continue
        if i == len(script) - 1:
            before_last = situation.text(state)
        sub.reset_utterance()
        t0 = time.perf_counter()
        await sub.update(text, rec(script[:i]), why="final")
        times.append(time.perf_counter() - t0)
    sit = state.get("situation") or {}
    recalled = list(sub.recalled)
    mem.db.close()
    return sit, situation.text(state), before_last, times, recalled


async def reply(llm, data, cfg, name, ident, about, script, sit_text, memories):
    v = {"name": name, "said": script[-1][1], "recent": rec(script[:-1]), "emotion": "happy",
         "memories": memories, "asks": False, "situation": sit_text, "notes": "", "time_since": "",
         "just_met": False, "identity": ident, "about_you": about, "max_sentences": 4}
    msgs = pipeline.render("reply", v, data)
    out = ""
    async for piece in without_thinking(llm.stream_chat(MODEL, msgs, 150, 0.8, purpose="EVAL-REPLY")):
        out += piece
    return first_person(" ".join(out.split()), name), msgs


def hit(pattern, text):
    return bool(pattern and re.search(pattern, text or "", re.I))


async def scenario(llm, key, sc, tmp, results):
    name, ident, about = PAIRS[sc["pair"]]
    cfg = cfg_for(name)
    print(f"\n=== {key}: {sc['what']} ===")
    for run in range(RUNS):
        sit, sit_text, before, times, recalled = await run_situation(
            llm, cfg, ident, about, sc["script"], tmp, sc.get("memories", []))
        problems = []
        for f, pat in (sc.get("sit_ok") or {}).items():
            if not hit(pat, sit.get(f, "")):
                problems.append(f"situation.{f} missing /{pat}/")
        for f, pat in (sc.get("sit_bad") or {}).items():
            if hit(pat, sit.get(f, "")):
                problems.append(f"situation.{f} has /{pat}/")
        if sc.get("sit_unchanged") and sit_text != before:
            problems.append("situation changed on 'So...'")
        results.setdefault(("situation", key), []).append(not problems)
        results.setdefault("times", []).append(times[-1])
        print(f"-- run {run + 1}: situation {'OK' if not problems else 'FAIL: ' + '; '.join(problems)} "
              f"({times[-1]:.2f} s last turn)\n   " + sit_text.replace("\n", "\n   "))
        mems = [{"memory": m["memory"]} for m in sc.get("memories", [])]
        for mode, data in MODES.items():
            old = mode == "old"
            ms = [{"memory": m["memory"].replace("Mia's", "your").replace("Mia", "you")} for m in mems] if old else mems
            text, _ = await reply(llm, data, cfg, name, ident, about, sc["script"], "" if old else sit_text, ms)
            bad = hit(sc.get("reply_bad"), text)
            results.setdefault((mode, key), []).append(not bad)
            print(f"   [{mode}] {'BAD ' if bad else ''}{text}")


# ---- a long conversation, live: the friend's replies go back into it (repeats, roles, finished activities) ------
LONG = ["Morning Mia! Ready for training?", "Let's warm up with a few laps.", "Okay, warm-up's done.",
        "Time for the overhead lift. Up you go!", "I've got you. Arms straight.", "And down. Nice one!",
        "Now step up onto my knee for the side pose.", "Arm out to the side. Perfect.", "Okay, come down.",
        "That's the workout finished. Let's pack up.", "We're home. I'm starving.", "Let's cook some pasta.",
        "Can you pass me the salt?", "Dinner's ready.", "This is really good.", "So...",
        "What should we watch tonight?", "Okay, let's watch that.", "That workout was awesome when I was holding "
        "you above my head.", "I'm getting sleepy.", "Okay. Goodnight Mia."]
LONG_BAD = [(r"\b(put me down|i'?m (up|in the air|up here)|(still )?holding me|you'?re (lifting|holding) me)\b", 10),
            (MIA_SWAP, 0)]           # (pattern, from which user line on it is wrong)


def repeats(replies, n=4):
    """Share of replies that reuse a 4-word run from an earlier reply."""
    seen, hits = set(), 0
    for r in replies:
        w = re.findall(r"[a-z']+", r.lower())
        grams = {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}
        hits += bool(grams & seen)
        seen |= grams
    return hits / max(1, len(replies))


async def long_conversation(llm, tmp, results):
    name, ident, about = PAIRS["skaters"]
    cfg = cfg_for(name)
    print("\n=== R: a long conversation, live (training, home, dinner, a film) ===")
    for run in range(RUNS):
        for mode, data in MODES.items():
            old = mode == "old"
            state = State(str(Path(tmp) / f"long_{run}_{mode[:3]}.json"))
            situation.clear(state)
            mem = Memory(str(Path(tmp) / f"long_{run}_{mode[:3]}.sqlite"))
            sub = Subconscious(lambda: cfg, llm, mem, state, roles=lambda: (ident, about))
            script, replies, bad = [], [], []
            for i, said in enumerate(LONG):
                if not old:
                    sub.reset_utterance()
                    await sub.update(said, rec(script), why="final")
                text, _ = await reply(llm, data, cfg, name, ident, about, script + [(U, said)],
                                      "" if old else situation.text(state), [])
                replies.append(text)
                script += [(U, said), (A_, text)]
                bad += [f"{i}: {text}" for pat, start in LONG_BAD if i >= start and hit(pat, text)]
            mem.db.close()
            rep = repeats(replies)
            results.setdefault((mode, "R roles"), []).append(not bad)
            results.setdefault((mode, "R repeats"), []).append(rep <= 0.15)
            print(f"-- run {run + 1} [{mode}]: {len(bad)} role / finished-activity slip(s), "
                  f"{rep:.0%} of replies reuse 4 words in a row")
            for i, (said, text) in enumerate(zip(LONG, replies)):
                print(f"   {i:2} Steve: {said}\n      Mia: {text}")
            for b in bad:
                print(f"   BAD {b}")
            if not old:
                print("   situation at the end:\n   " + situation.text(state).replace("\n", "\n   "))


# ---- memory scenarios ----------------------------------------------------------------------------------------
PRONOUNS = r"\b(I|me|my|you|your)\b"


async def memory_scenarios(llm, tmp, results):
    cfg = cfg_for("Mia")
    if not ONLY or "H" in ONLY:
        print("\n=== H: memories in the third person, right names and roles ===")
        leaving = ("Steve: By the way, my cat is called Skittles.\nMia: Aww, Skittles! What colour is she?\n"
                   "Steve: Ginger. She sleeps on my skates.\nMia: Haha, cute.")
        finished = ("- Steve and Mia finished their skating workout: Steve lifted Mia overhead and then held her in a "
                    "side pose while she stood on his knee.")
        for run in range(RUNS):
            out = await extract_memories(llm, MODEL, "Mia", leaving, cfg, MIA, STEVE, [], finished)
            facts = [m["memory"] for m in out]
            ok = (any(re.search(r"steve's (ginger )?cat|steve has a (ginger )?cat", f, re.I) for f in facts)
                  and not any(re.search(r"mia's (ginger )?cat|mia has a (ginger )?cat", f, re.I) for f in facts)
                  and not any(re.search(PRONOUNS, f) for f in facts)
                  and not any(re.search(r"mia (lifted|held|supported) steve", f, re.I) for f in facts)
                  and any(re.search(r"steve[^.]*(lifted|held)[^.]*mia", f, re.I) for f in facts))
            results.setdefault(("memory", "H"), []).append(ok)
            print(f"-- run {run + 1}: {'OK' if ok else 'FAIL'}\n   " + "\n   ".join(facts or ["(none)"]))
    if not ONLY or "L" in ONLY:
        print("\n=== L: nothing worth remembering ===")
        leaving = "Steve: Hi.\nMia: Hey!\nSteve: How are you?\nMia: Good, you?\nSteve: Yeah, good.\nMia: Nice."
        for run in range(RUNS):
            out = await extract_memories(llm, MODEL, "Mia", leaving, cfg, MIA, STEVE, [], "")
            results.setdefault(("memory", "L"), []).append(not out)
            print(f"-- run {run + 1}: {'OK' if not out else 'FAIL'}  " + " | ".join(m["memory"] for m in out))
    if not ONLY or "I" in ONLY:
        print("\n=== I: the same preference again is not stored twice (similarity) ===")
        mem = Memory(str(Path(tmp) / "dup.sqlite"))
        base = {"category": "concept", "category2": "", "emotion": "", "about": "user",
                "keywords": ["chocolate", "ice-cream"], "memory": "Steve loves chocolate ice-cream."}
        vec, _ = await near_duplicate(cfg, llm, mem, base)
        mid = mem.add("concept", base["memory"], base["keywords"], about="user")
        mem.store_vectors(emb_key(EMB), [(mid, vec)])
        for text, same in (("Steve says chocolate ice-cream is the best.", True),
                           ("Steve thinks chocolate ice-cream is the best ice-cream.", True),
                           ("Steve now likes strawberry ice-cream best, not chocolate.", False),
                           ("Steve's sister lives in Oslo.", False)):
            m = {**base, "memory": text}
            v, _ = await near_duplicate(cfg, llm, mem, m)
            s = mem.nearest(emb_key(EMB), v, 1)[0][0]
            limit = float(cfg["memory"].get("duplicate_similarity", 0.9))
            print(f"   {s:.3f} {'(same)' if same else '(different)'} {text} -> {'skip' if s >= limit else 'store'}")
            results.setdefault(("memory", "I"), []).append((s >= limit) == same)
        mem.db.close()
    if not ONLY or "J" in ONLY:
        print("\n=== J: a changed preference updates the old memory when sleeping ===")
        for run in range(RUNS):
            mem = Memory(str(Path(tmp) / f"chg{run}.sqlite"))
            old = mem.add("concept", "Steve loves chocolate ice-cream.", ["chocolate", "ice-cream"], about="user")
            leaving = ("Steve: You know what, I don't like chocolate ice-cream anymore.\nMia: What? Since when?\n"
                       "Steve: Strawberry is my favourite now.\nMia: Wow, big change!")
            out = await extract_memories(llm, MODEL, "Mia", leaving, cfg, MIA, STEVE,
                                         [{"memory": "Steve loves chocolate ice-cream."}], "")
            for m in out:
                mem.add(m["category"], m["memory"], m["keywords"], m["category2"], m["emotion"], m["about"])
            report = {"kept": 0, "rewritten": 0, "merged": 0}
            for m in [r for r in mem.all() if r["id"] != old]:
                if mem.get(m["id"]):
                    await tidy_one(cfg, llm, mem, m, "Mia", [c for c in cfg["memory"]["categories"]], report)
            final = [r["memory"] for r in mem.all()]
            ok = (any("strawberry" in f.lower() for f in final)
                  and not any(re.search(r"loves chocolate|likes chocolate|favou?rite is chocolate", f, re.I)
                              and "strawberry" not in f.lower() for f in final))
            results.setdefault(("memory", "J"), []).append(ok)
            print(f"-- run {run + 1}: {'OK' if ok else 'FAIL'} {report}\n   " + "\n   ".join(final))
            mem.db.close()


async def main():
    llm = OllamaLLM()
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        for key, sc in SCENARIOS.items():
            if ONLY and key not in ONLY:
                continue
            await scenario(llm, key, sc, tmp, results)
        await memory_scenarios(llm, tmp, results)
        if not ONLY or "R" in ONLY:
            await long_conversation(llm, tmp, results)
    print("\n=== summary (passes / runs) ===")
    rows = {}
    for (kind, key), oks in ((k, v) for k, v in results.items() if k != "times"):
        rows.setdefault(kind, {})[key] = f"{sum(oks)}/{len(oks)}"
    for kind, cols in rows.items():
        print(f"{kind:16} " + "  ".join(f"{k}:{v}" for k, v in sorted(cols.items())))
    if results.get("times"):
        t = results["times"]
        print(f"end-of-turn call (emotion + Imagine + situation + search): median {statistics.median(t):.2f} s, "
              f"max {max(t):.2f} s")


if __name__ == "__main__":
    asyncio.run(main())
