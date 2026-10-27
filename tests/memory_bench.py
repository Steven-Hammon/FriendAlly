"""Memory recall benchmark, outside the app: how fast and how accurate is finding a memory among 500 ... 10,000?

Builds memory files of different sizes from realistic made-up memories ("The user's cousin Mia has a cat named
Pepper"), plants 30 known memories among them, and then looks for each planted one three ways:
  words     the app's full-text search with what the user said
  said      an embedding of what the user said
  imagined  an embedding of an IMAGINED memory: the language model guesses what the perfect memory to recall
            would look like ("The user has a dog they love"), and we look for real memories like it (HyDE)
It reports, per size and embedding model: time to embed every memory (and per memory), time to embed a query,
search time, and how often the planted memory comes back first / in the top 5 / in the top 10.

    .venv\\Scripts\\python tests\\memory_bench.py [--models nomic-embed-text,embeddinggemma-2:270m]
                                                  [--sizes 500,1000,2000,5000,10000] [--device cpu|gpu] [--tags]
Results: runtime_test/membench/results_<time>.md (and the memory files, reused between runs)
"""
import argparse
import asyncio
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from adapters.llm import OllamaLLM  # noqa: E402
from core.memory import Memory  # noqa: E402

OUT = ROOT / "runtime_test" / "membench"

# ---- made-up memories (distractors) ---------------------------------------------------------------------------
NAMES = ("Mia Liam Olivia Noah Ava Ethan Sophia Lucas Isla Jack Chloe Leo Grace Oscar Zoe Henry Ruby Max Ella Sam "
         "Lily Tom Hannah Ben Amelia Josh Sarah Dan Emma Luke Kate Ryan Nina Paul Lucy Mark Jess Adam Holly Owen "
         "Maya Finn Ivy Cole Rose Jake Erin Theo Tara Alex Megan Kai Freya Will Abby Reece Molly Seth Ellie Dean").split()
RELATIONS = ("mum dad brother sister cousin aunt uncle grandma grandpa nephew niece boss coworker neighbour friend "
             "best friend partner flatmate teacher doctor coach landlord son daughter").split(" ")
PETS = "dog cat rabbit parrot goldfish hamster lizard horse budgie tortoise ferret guinea pig".split(" ")
PET_NAMES = ("Pepper Rocky Bella Luna Milo Daisy Charlie Coco Oreo Teddy Ziggy Bruno Poppy Rusty Maple Pickles "
             "Nugget Hazel Ollie Waffles Mochi Pippin Bandit Willow").split()
PLACES = ("Melbourne Sydney Perth Adelaide Hobart Darwin Cairns Auckland London Paris Tokyo Berlin Rome Dublin "
          "Vancouver Denver Austin Lisbon Prague Bali Fiji Singapore Seoul Oslo Madrid Brisbane").split()
SPOTS = ("the beach,the gym,the library,the park,the markets,the river,the old cinema,the bakery,the pub,"
         "the skate park,the lake,the hills,the pool,the bookshop,the train station,the farm,the museum").split(",")
ACTIVITIES = ("hiking,surfing,painting,baking,chess,gardening,yoga,fishing,knitting,rock climbing,cycling,"
              "photography,woodwork,running,swimming,camping,skating,pottery,guitar,piano,dancing,gaming,"
              "bird watching,kayaking,tennis,golf,sewing,writing poems,learning Spanish,coding").split(",")
FOODS = ("sushi,lasagne,pho,tacos,pancakes,curry,dumplings,ramen,pavlova,meat pies,pizza,risotto,"
         "fish and chips,laksa,burgers,salad,banana bread,brownies,lamingtons,noodles").split(",")
OBJECTS = ("a red car,an old guitar,a vintage camera,a blue bike,a tiny tent,a new laptop,a fancy watch,"
           "a broken phone,a big couch,a record player,a telescope,a sewing machine,a kayak,a drone").split(",")
FEELINGS = "happy sad excited worried proud nervous angry grateful lonely relaxed stressed hopeful".split()
TEMPLATES = [
    "The user's {rel} {name} lives in {place}.",
    "The user's {rel} {name} has a {pet} named {petname}.",
    "The user went {act} at {spot} with {name}.",
    "The user loves {food} from a place near {spot}.",
    "The user is learning {act} on weekends.",
    "The user bought {obj} last month.",
    "The user's {rel} {name} is moving to {place} next year.",
    "The user felt {feel} after {act} with their {rel}.",
    "The user wants to visit {place} with {name}.",
    "The user's {rel} {name} works at {spot}.",
    "The user cooked {food} for {name}'s birthday.",
    "The user is saving up for {obj}.",
    "The user used to do {act} when they were a kid.",
    "The user's {rel} {name} is really into {act}.",
    "The user hates {food} but {name} loves it.",
    "The user lost {obj} at {spot}.",
    "The user met {name} at {spot} years ago.",
    "The user's {pet} {petname} is scared of {spot}.",
    "The user is {feel} about their trip to {place}.",
    "The user and {name} argued about {act}.",
]
CATS = {"rel": "person", "name": "person", "pet": "object", "place": "place", "spot": "place", "act": "process",
        "food": "object", "obj": "object", "feel": "concept"}

# ---- planted memories: (memory, category, emotion, keywords, what the user says, in other words) ------------------
PLANTED = [
    ("The user's dog is a beagle named Biscuit.", "object", "happy", ["dog", "beagle", "Biscuit"],
     "How's my pup doing, do you think?"),
    ("The user's sister Ann lives in Brisbane.", "person", "", ["sister", "Ann", "Brisbane"],
     "Do you remember my sister's name?"),
    ("The user is running a half marathon in November.", "event", "nervous", ["half marathon", "running", "November"],
     "I'm so nervous about my big race."),
    ("The user hates horror movies but loves comedies.", "concept", "", ["movies", "horror", "comedy"],
     "Want to watch something scary tonight?"),
    ("The user gets coffee at Rosie's cafe near the train station every morning.", "place", "", ["coffee", "Rosie's", "cafe"],
     "Where do I usually grab my morning brew?"),
    ("The user's grandfather Walter passed away in March.", "person", "sad", ["grandfather", "Walter", "passed away"],
     "I've been missing my grandpa a lot lately."),
    ("The user is allergic to peanuts.", "concept", "worried", ["allergy", "peanuts"],
     "Should I try that satay chicken at the party?"),
    ("The user started a new job as a nurse at St Vincent's hospital.", "event", "excited", ["nurse", "job", "hospital"],
     "Work was crazy busy on the ward today."),
    ("The user's car is a green 2009 Toyota Corolla that keeps breaking down.", "object", "annoyed", ["car", "Corolla"],
     "Ugh, my ride wouldn't start again this morning."),
    ("The user is afraid of heights.", "concept", "scared", ["heights", "fear"],
     "My friends want me to go up the Sky Tower with them."),
    ("The user plays bass guitar in a band called The Lazy Owls.", "process", "proud", ["bass", "band", "Lazy Owls"],
     "We've got a gig on Saturday night!"),
    ("The user's daughter Lily turns six in June.", "person", "happy", ["daughter", "Lily", "birthday"],
     "I need ideas for my kid's party."),
    ("The user is vegetarian.", "concept", "", ["vegetarian", "meat"], "What should I order at the steakhouse?"),
    ("The user broke their left wrist skateboarding last year.", "event", "", ["wrist", "skateboarding", "broke"],
     "My arm still aches when it rains."),
    ("The user grew up in a small town called Mudgee.", "place", "", ["Mudgee", "hometown", "grew up"],
     "I'm heading back to where I was raised for Christmas."),
    ("The user is studying for an accounting degree at night school.", "process", "stressed", ["accounting", "study"],
     "I have an exam on depreciation tomorrow."),
    ("The user's best friend Marco moved to Canada.", "person", "sad", ["Marco", "best friend", "Canada"],
     "I miss hanging out with my bestie."),
    ("The user loves making sourdough bread on Sundays.", "process", "happy", ["sourdough", "baking", "Sunday"],
     "My starter is bubbling nicely today."),
    ("The user has a fear of spiders after one bit them as a child.", "concept", "scared", ["spiders", "fear"],
     "There's a huge huntsman on my ceiling!"),
    ("The user's partner Jordan works as a firefighter.", "person", "proud", ["partner", "Jordan", "firefighter"],
     "My other half had a scary call-out last night."),
    ("The user is planning a trip to Japan next April.", "event", "excited", ["Japan", "trip", "April"],
     "I just booked my flights to Tokyo!"),
    ("The user can't stand the taste of coriander.", "concept", "", ["coriander", "taste"],
     "This salsa has that soapy herb in it."),
    ("The user's cat Mittens is seventeen years old.", "object", "worried", ["cat", "Mittens", "old"],
     "My old kitty isn't eating much."),
    ("The user volunteers at the animal shelter on Thursdays.", "process", "happy", ["volunteer", "animal shelter"],
     "We had a litter of puppies come in today."),
    ("The user's mum is recovering from knee surgery.", "person", "worried", ["mum", "knee", "surgery"],
     "Mum's physio is going slowly."),
    ("The user wants to learn to play the cello.", "process", "hopeful", ["cello", "learn", "music"],
     "I saw a string quartet and I'm hooked."),
    ("The user's favourite band is Crowded House.", "concept", "", ["Crowded House", "band", "music"],
     "Guess who's touring again this summer?"),
    ("The user is lactose intolerant.", "concept", "", ["lactose", "dairy", "milk"],
     "Can I have the cheesecake, do you think?"),
    ("The user's brother Sam is getting married in October.", "event", "excited", ["brother", "Sam", "wedding"],
     "I have to write a best man speech."),
    ("The user drives a forklift at a warehouse in Dandenong.", "process", "", ["forklift", "warehouse", "Dandenong"],
     "My shift loading trucks was exhausting."),
]

IMAGINE_PROMPT = """The user is saying: "{text}"

Imagine the long-term memory a close friend would most want to recall right now to answer naturally, as if you
remembered it. Guess boldly what it might be. Write ONE sentence in the style of a memory about the user, for
example "The user's dog is a beagle named Biscuit." or "The user is afraid of heights." No preamble."""


IMAGINE_PLAIN = """The user is saying: "{text}"

What would a close friend remember about the user that fits this best? Write the most likely memory as ONE short
sentence in the style of a memory about the user, about the subject only, with no made-up names or details, for
example "The user has a dog." or "The user is afraid of heights." or "The user has a sister." No preamble."""


def distractors(n, seed=7):
    rnd = random.Random(seed)
    out, seen = [], set()
    while len(out) < n:
        t = rnd.choice(TEMPLATES)
        slots = {"name": rnd.choice(NAMES), "rel": rnd.choice(RELATIONS), "pet": rnd.choice(PETS),
                 "petname": rnd.choice(PET_NAMES), "place": rnd.choice(PLACES), "spot": rnd.choice(SPOTS),
                 "act": rnd.choice(ACTIVITIES), "food": rnd.choice(FOODS), "obj": rnd.choice(OBJECTS),
                 "feel": rnd.choice(FEELINGS)}
        text = t.format(**slots)
        if text in seen:
            continue
        seen.add(text)
        used = [k for k in slots if "{" + k + "}" in t]
        cat = CATS[used[0]] if used else "concept"
        kws = [slots[k] for k in used if k not in ("feel",)][:4]
        emo = slots["feel"] if "{feel}" in t else rnd.choice(["", "", "happy", "sad", "excited", "worried"])
        out.append((text, cat, emo, kws))
    return out


def tagged(memory, cat, emo, kws):
    """The memory text + its tags, the way the app would embed it with --tags."""
    return f"{memory} | Category: {cat} | Emotion: {emo or 'none'} | Keywords: {', '.join(kws)}"


def build(size, tags):
    """A memory file with `size` memories: the 30 planted ones spread among made-up ones."""
    path = OUT / f"mem_{size}{'_tags' if tags else ''}{'_gp' if GEMMA_PROMPTS else ''}.sqlite"
    if path.exists():
        return path, Memory(str(path))
    mem = Memory(str(path))
    fill = distractors(size - len(PLANTED))
    rnd = random.Random(size)
    slots = sorted(rnd.sample(range(size), len(PLANTED)))
    planted = iter(PLANTED)
    fill_it = iter(fill)
    for i in range(size):
        if i in slots:
            m, c, e, k, _ = next(planted)
        else:
            m, c, e, k = next(fill_it)
        mem.add(c, m, k + ([f"emotion:{e}"] if (tags and e) else []))
    return path, mem


def doc_text(m, tags):
    """What gets embedded for a memory: the plain text (as the app does now), or text + tags (--tags)."""
    if not tags:                                   # the memory and its keywords (the app before tags)
        kws = [k for k in m["keywords"] if not k.startswith("emotion:")]
        return f"{m['memory']} ({', '.join(kws)})" if kws else m["memory"]
    emo = next((k.split(":", 1)[1] for k in m["keywords"] if k.startswith("emotion:")), "")
    kws = [k for k in m["keywords"] if not k.startswith("emotion:")]
    return tagged(m["memory"], m["category"], emo, kws)


GEMMA_PROMPTS = "--gemma-prompts" in sys.argv


def prefix(model, kind):
    if "embeddinggemma" in model and GEMMA_PROMPTS:   # the model card's task prompts
        return "task: search result | query: " if kind == "query" else "title: none | text: "
    if "nomic" in model:
        return "search_query: " if kind == "query" else "search_document: "
    return ""


async def imagine_all(llm, model, plain=False):
    cache = OUT / ("imagined_plain.json" if plain else "imagined.json")
    done = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    for *_, said in PLANTED:
        if said not in done:
            out = await llm.json_chat(model, [{"role": "user", "content": (IMAGINE_PLAIN if plain else IMAGINE_PROMPT).format(text=said)}],
                                      {"type": "object", "required": ["memory"], "properties": {"memory": {"type": "string"}}},
                                      temperature=0.3, max_tokens=80, purpose="BENCH-IMAGINE")
            done[said] = " ".join(str(out.get("memory", "")).split())
            print(f"  imagined: {said!r} -> {done[said]!r}", flush=True)
    cache.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    return done


def rank_of(hits, target):
    for i, r in enumerate(hits):
        if r["memory"] == target:
            return i + 1
    return None


async def run(args):
    OUT.mkdir(parents=True, exist_ok=True)
    llm = OllamaLLM()
    t0 = time.perf_counter()
    imagined = await imagine_all(llm, args.llm)
    plain = await imagine_all(llm, args.llm, plain=True)
    print(f"imagined memories ready ({time.perf_counter() - t0:.1f}s)")
    cpu = args.device == "cpu"
    lines = [f"# Memory recall benchmark ({time.strftime('%Y-%m-%d %H:%M')})", "",
             f"Embedding on the {'processor' if cpu else 'graphics card'}; tags in the memories: {args.tags}; "
             f"imagined memories by {args.llm}.", "",
             "| model | memories | embed all (s) | per memory (ms) | query embed (ms) | vector search (ms) | "
             "word search (ms) | words: 1st / top5 / top10 | said: 1st / top5 / top10 | imagined (bold): 1st / top5 / top10 | "
             "imagined (plain): 1st / top5 / top10 |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for model in args.models:
        for size in args.sizes:
            path, mem = build(size, args.tags)
            # embed everything (stored per model in the file, so a re-run only times the query side)
            todo = mem.missing_vectors(model, 100000)
            t_embed = None
            if todo:
                t1 = time.perf_counter()
                for i in range(0, len(todo), 64):
                    batch = todo[i:i + 64]
                    vecs = await llm.embed(model, [prefix(model, "doc") + doc_text(m, args.tags) for m in batch], cpu=cpu)
                    mem.store_vectors(model, [(m["id"], v) for m, v in zip(batch, vecs)])
                t_embed = time.perf_counter() - t1
            stats = {"words": [], "said": [], "imagined": [], "plain": []}
            t_q, t_v, t_w = [], [], []
            for target, cat, emo, kws, said in PLANTED:
                t2 = time.perf_counter()
                _, hits = mem.search(None, said, 10)
                t_w.append(time.perf_counter() - t2)
                stats["words"].append(rank_of(hits, target))
                for kind, text in (("said", said), ("imagined", imagined[said]), ("plain", plain[said])):
                    t3 = time.perf_counter()
                    vec = (await llm.embed(model, [prefix(model, "query") + text], cpu=cpu))[0]
                    t_q.append(time.perf_counter() - t3)
                    t4 = time.perf_counter()
                    near = mem.nearest(model, vec, 10)
                    t_v.append(time.perf_counter() - t4)
                    stats[kind].append(rank_of([r for _, r in near], target))

            def score(ranks):
                n = len(ranks)
                at = lambda k: sum(1 for r in ranks if r and r <= k)
                return f"{at(1)}/{n} · {at(5)}/{n} · {at(10)}/{n}"
            per = f"{t_embed / size * 1000:.1f}" if t_embed else "(stored)"
            row = (f"| {model} | {size} | {t_embed:.1f} | {per} | " if t_embed else f"| {model} | {size} | (stored) | - | ") + \
                  (f"{np.median(t_q) * 1000:.0f} | {np.median(t_v[1:]) * 1000:.1f} (first {t_v[0] * 1000:.0f}) | "
                   f"{np.median(t_w) * 1000:.1f} | {score(stats['words'])} | {score(stats['said'])} | "
                   f"{score(stats['imagined'])} | {score(stats['plain'])} |")
            print(row, flush=True)
            lines.append(row)
            if size == args.sizes[-1]:
                misses = [(PLANTED[i][4], stats["imagined"][i]) for i in range(len(PLANTED)) if not stats["imagined"][i] or stats["imagined"][i] > 5]
                lines.append(f"|  | misses (imagined, not in top 5) at {size}: {misses} |||||||||")
    res = OUT / f"results_{time.strftime('%H%M%S')}.md"
    res.write_text("\n".join(lines) + "\n\n## Imagined memories (bold | plain)\n\n" +
                   "\n".join(f"- \"{k}\" -> {v} | {plain.get(k)}" for k, v in imagined.items()) + "\n",
                   encoding="utf-8")
    print(f"\nwritten: {res}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="nomic-embed-text")
    ap.add_argument("--sizes", default="500,1000,2000,5000,10000")
    ap.add_argument("--device", default="cpu", choices=["cpu", "gpu"])
    ap.add_argument("--llm", default="qwen3.5:4b")
    ap.add_argument("--tags", action="store_true")
    ap.add_argument("--gemma-prompts", action="store_true", help="embeddinggemma's task prompts")
    a = ap.parse_args()
    a.models = [m.strip() for m in a.models.split(",") if m.strip()]
    a.sizes = [int(s) for s in a.sizes.split(",")]
    asyncio.run(run(a))
