# Prompt Builder — plan (agreed; built in version 2.0, see the version log in Project_Plan.md)

**What it is:** the prompts FriendAlly has today, converted into a format where every step of a turn is visible
and can be improved by adding, removing and moving **entries** — plus the agreed improvements to imagined memories
and guesses. Parts the program needs are shown but locked. Improved steps can be shared, so friends get smarter
as people refine them.

**Since 2.4:** *Notes* were replaced by the **Current situation** step (asked with Imagine and the final emotion,
every turn), the Reply sees the roles, the situation and the last 8 lines, and *Memories* work from what finished
in the situation and the lines leaving the memory window. The tables below describe 2.0; the version log in
Project_Plan.md has the changes.

---

## 1. The path through a turn

| # | When | Step | Typical time (RTX 3060) |
|---|------|------|------|
| — | **While you talk** (each new piece of speech) | **Live emotion** — how your friend feels about what you're saying; drives the emotion videos | ~0.5 s each |
| 1 | **You finish** (1 s of silence) | final transcript | 1.0 s + ~0.5 s |
| 2 | right after | **Imagine** — the emotion with your final words, and the instant thought: what this is about + a guess at the answer (one request) | ~1.3 s |
| 3 | right after | **Memory search** — memories that mean the same as the thought, plus a word search (not an LLM) | ~0.05 s |
| 4 | right after | **Judge** — scores the memories found; the program keeps the best, or, if nothing relevant was found, the guess, labelled as imagined | ~0.5 s |
| 5 | right after | **Reply** — your friend answers with the memories and context | first words ~0.4 s |

Measured end of speech → first audio: 3.4–4.6 s.

Separate groups, outside a turn:
- **When the window opens:** *Where we left off* → *Greeting*
- **Memory making** (after a reply, when old lines leave the conversation): *Notes*, *Memories*, *About you*
- **While asleep:** *Tidy memories*

---

## 2. How a step is edited

A step is a list of entries. Each entry: **✔ on/off**, **↑ Move up**, **↓ Move down**, **✕ Remove**.
**+ Add entry** opens a popup with everything that can be added at that step:

**Your own text** — any words.

**Stored entries** — texts written once and usable in any step (per friend; they go with Export):
- **Identity** — who your friend is (the same text as in Character)
- **Rules** — how they talk
- **About you** *(new)* — a short profile of the user (see 5)
- **+ New stored entry** — e.g. "Speaking style", "Things to avoid"

**Live information** — filled in at that moment (only what exists at that step is offered):

| Entry | What it contains | Where it can be used |
|-------|------------------|---------------------|
| **What you said** | your words (so far, while you talk) | every step |
| **Conversation** | the last N lines (you set N) | every step except Judge |
| **Emotion** | how your friend feels (while you talk: the emotion so far) | every step |
| **The thought** | from Imagine: what it's about + the guess | Judge, Reply |
| **Memories found** | what the search found, to be scored | Judge |
| **Memories** | what's remembered this turn (or the labelled guess) | Reply, Greeting |
| **Notes** | short notes about recent chats | Imagine, Reply, Greeting |
| **Situation** | the date and time, how long since the last chat, whether you've only just met | every step |

(Today's "Their own life" facts become ordinary memories — see 4 — so they're found like any other memory.)

### 2.1 Main entries and sub-entries: things that disappear together

Any live entry can be a **main** entry with **sub-entries** before and after it (indented underneath). If the
main entry is empty, it and all its sub-entries are left out. Sub-entries can be text, stored entries or other
live entries (which can have their own sub-entries — a small tree).

```
✔ Memories (max 2)                              ← main entry
    before  ✔ Text: "Based on the following memories:"
    after   ✔ Text: "This is background only. Only talk about it if it's crucial to the conversation."
    if empty: (•) leave it all out   ( ) say instead: "______"
```

Entries that aren't inside a main entry always stay (a live entry on its own just adds nothing when it's empty).

### 2.2 Locked entries 🔒

The parts the program depends on — mainly **"Answer format"** (which fields come back, the allowed choices such as
the list of emotions) — appear as locked entries: you see the exact words, but can't edit or remove them. You never
write JSON; everything else is yours to improve.

### 2.3 Seeing what the model gets

On every step:
- **Preview prompt** — the full prompt as the model would get it, with a tick per live entry: *pretend it has data*
  (sample or the last real data), so you can see it with and without.
- **What was sent last** — the real prompt and answer from the last time this step ran. (Today this exists for
  every step but is hidden in one dropdown; it moves onto each step.)
- **Test this step** — runs it now and shows the answer and the time.
- A speed hint ("about 0.5 s") and the total for a turn.
- **Default** (this step) and **All steps to default**.

---

## 3. The steps — today's prompts, converted (plus the agreed changes)

Defaults are today's prompts word for word, except where marked **change**.

**Live emotion** (while you talk) — role · Conversation (4 lines) · What you said (so far) · Emotion (so far) ·
"{name} is an emotionally expressive close friend…" · 🔒 Answer format (emotion + strength from your lists).

**1–2 Imagine** (when you finish) — the Live emotion entries with your *final* words, then: role · Conversation
(2 lines) · What you said · Emotion *(change: added)* · "Picture what this is about…" · 🔒 Answer format:
- *about* — the plain thought, used for the search ("A man the user met who had a clothes bag.")
- *guess* — the instant answer with details ("A bald man.") *(change: was a separate step)*
- *subject* (1–4 words, for the judge), *keywords*, *asks_to_remember*

**3 Memory search** — not an LLM, so no prompt to word. The embedding model turns text into a "meaning
fingerprint" and finds memories with the closest fingerprints. The step shows: 🔒 searched with *about*; how each
memory is fingerprinted (its sentence + who it's about, categories, emotion, keywords — editable); settings
(found by meaning 4, minimum similarity 0.35, found by words 3, model, processor/graphics card).

**4 Judge** — role · What you said · The thought (subject) · "'You', 'your', 'over there' mean {name}…" · Memories
found · "Score each 0–1…" · 🔒 Answer format. The **program** keeps scores ≥ *Recall threshold*, at most *Max
recalled*. *Change:* the **guess is judged too**, as one more candidate: if a real memory passes, the guess isn't
used; if none pass, the guess is used only if it passes the same threshold. So the threshold controls how much
your friend remembers *and* imagines (lower = more), and the friend then decides whether to mention it. (On turns
where the search finds nothing, the judge still runs to score the guess: ~0.4 s.)

**5 Reply** — Rules · Identity · About you *(change: new)* · Emotion · group "Memories" · Notes · Situation · then
the Conversation (40 lines) as real chat turns (always last; can be shortened) · then What you said.
A guess appears among the memories, clearly labelled *(change)*, and the Memories entry says both are background
only — so your friend mentions a memory or a guess only when it's crucial (asked "What colour is Bob's bike?"),
like a person who often doesn't say what pops into their head:
```
Based on the following memories:
- (IMAGINED — NOT A REAL MEMORY. A guess that popped into your head; it may well be wrong.) Bob's bike is red.
This is background only. Only talk about it if it's crucial to the conversation.
```

**Where we left off / Greeting** — as today; *change:* Emotion and Memories (about the last chat) available.

**Memory making** *(change)*:
- **Notes** — as today.
- **Memories** — one step for memories about anyone (you, your friend, other people), from what both of you
  said, each with who it's about, up to 2 categories, the emotion and keywords (see 4). Replaces "Memories about
  you" + "Their own life".
- **About you** — updates the About you profile when something crucial comes up (see 5).

**Tidy memories** (asleep) — as today, for all memories; also keeps About you short and current.

---

## 4. Memories about anyone

Like a person's memory: about yourself, about others. One kind, written in the third person with names:
- "The user has a son named Jack."
- "Poppy's tree house is made of old wood and covered in green leaves."
- "Mia, the user's sister, lives in Brisbane."

Existing "Their own life" facts ("My house is…") are rewritten in the third person once (during sleep).

## 5. About you

A short paragraph about the user, always in front of your friend (like Identity, but about you), e.g.
*"The user is a husband who makes AI programs and plays the guitar. He has a wife and two sons."*
- Editable in Settings; kept short (~60 words).
- Updated by the *About you* memory-making step when something crucial comes up (name, gender, family, work,
  home, big life changes); tidied in sleep.
- Tick: *Let {name} update this* (off for people who'd rather write it themselves).
- It's private and grows from experience, so it belongs with **Memories** (exported / imported only with them),
  not with Prompts.

## 6. Agreed

1. Live emotion while you talk; the final emotion uses your last words (inside Imagine).
2. The instant thought has two parts in one answer: *about* (searched with) and *guess* (used only when nothing
   relevant is found). Measured (10,000 memories, embeddinggemma): searching with the plain thought put the right
   memory in the top 10 for 15 of 30; with invented details, 11 of 30. Like the brain: the plain thought finds
   Bob; if there's no Bob, the guess ("a bald man") is what's left.
3. The program picks the memories from the judge's scores.
4. The guess is judged like a memory; it's used only when no real memory passes and it passes the threshold
   itself, labelled as imagined. Memories and guesses are "background only, mention if crucial" — the friend
   decides. A small model will sometimes get this wrong; the threshold and the wording are the controls.
5. Memory making and sleep in the same builder.
6. What was sent last, Preview prompt and Test on every step.
7. One kind of memory about anyone; an About you profile (with Memories, for privacy).
8. Main entries with sub-entries that disappear together.
9. Prompts are part of the character: saved with the friend, exported and imported with them.

## 7. Importing parts of a friend (and defaults)

A friend file (.zip) has four parts. **Import** shows a tick for each part that's in the file:

| Part | What's in it |
|------|-------------|
| **Identity** | identity text, photo, voice (the name: see below) |
| **Prompts** | all steps, stored entries (Rules and your own), conversation style (max sentences, temperature, ...), memory settings, emotion strengths; **emotions** that the friend doesn't have yet (linked to the idle video) |
| **Videos** | idle and emotion videos, the emotions and their video links, sleeping video, mouth looks (with their defaults), crossfade |
| **Memories** | memories, conversations, notes, About you |

**Into:** a **new friend**, or an **existing friend** (only the ticked parts are replaced).

- **Before replacing anything**, the existing friend is exported to `backups\<Name> <date time>.zip` (shown in the
  import list, so going back is just another import).
- **Warning**, written for what's ticked, e.g.
  *"Replace Poppy's Videos and Memories with Conan's?
  · Videos: Conan's videos are added; his emotions take over Poppy's emotions with the same name; his idle and
  sleeping videos are used.
  · Memories: Poppy's memories, conversations, notes and About you are replaced — she won't remember what she knew.
  A backup of Poppy is saved first."*
- **Name:** stays the same. When Identity is imported into an existing friend: *"Also change Poppy's name to
  Conan?"* — yes changes it everywhere it's shown; the folder is renamed the next time FriendAlly starts (while a
  friend is loaded, their files are open).
- **Emotions:** Prompts adds emotions the friend doesn't have (without videos); Videos adds and takes over
  same-named emotions with their videos. If both are ticked, Videos wins. Emotions only the existing friend has
  stay, with their own videos.
- **Videos:** an imported video **replaces** the friend's video with the same name (importing a character again
  never piles up copies). "(1)" names only happen within one import, when two different videos share a name
  (e.g. `sad\Video1.mp4` and `depressed\Video1.mp4`). Other videos stay (*Remove unused videos* tidies up).
- **Memories** replace, never merge (two people's memories mixed into one is a Tuvix; the backup covers
  mistakes).

**Defaults** = what the friend started with: the starter, the imported file, or FriendAlly's defaults for a new
friend. A later import of a part makes that part's new default.
- **Save prompts** saves your edits; it doesn't change the defaults.
- **Restore default prompts** goes back to them (mouth looks already do this per video).
- To keep improved prompts as a new default: export the friend and import its Prompts part.

## 8. Building it (agreed — version 2.0)

Existing friends on the first sleep after the update: their memories about the user are summarised once into
About you, and their "own life" facts are rewritten in the third person.

1. Engine: steps as entry lists (text / stored / live / locked / groups); defaults identical to today's prompts,
   checked word for word.
2. Imagine with *about* + *guess*; guess into the memories; memories about anyone (+ one-time rewrite of
   "own life" facts); About you.
3. Storage per friend; today's edited prompts converted; Export; Import by parts into a new or existing friend
   (backup first, warning, name question, emotion rules), defaults per part.
4. Settings: the path as a timeline, step cards, entry editor (✔ ↑ ↓ ✕, + Add entry popup, groups), stored
   entries, Preview prompt, What was sent last, Test this step, speed hints.
5. Tests: prompts identical by default; recall (offline 8/8, at scale 14–16 of 30); guesses; live spoken latency.
