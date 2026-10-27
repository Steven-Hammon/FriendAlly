#FriendAlly
"Your little local friend."

Intent: I want a local avatar on my computer, that I can talk to as if it's a real being. Something I can customise easily. I want it to be as life-like as possible, but still very basic. It doesn't have to be intelligent. It's like the old Clippy for windows (but not an actual assistant), or the Razer AVA: 3D but for a computer. The difference is the life-like elements of this program, making it seem more alive and more of a real person. I want it sitting there idle and I can talk to it as if it's a part of the family. The customisation is in the identity, and settings, and models I want to run it with. Really, I just want a cute avatar that feels like a real being I can talk to. The more you can make it simpler, more easily customised, and more life-like, the better. Where possible, use already established open source projects to avoid reinventing the wheel. If you need anything from me, ask. Instead of Jev, there is Laya which could be a possibility. There is also maybe R2T2. The content in here is a suggestion, but if you find a better alternative, use that instead. This spec isn't the rule. It's the guide, and fall back if nothing else is better. You can search for things and limit the search to the last month to get the latest informtion. If you find a better way to accomplish the life-like intent, that's probably worth exploring. Be willing to change the spec to anything you know for a fact is more efficient, or better for accomplishing the project.

Step 1: Create a Project_Plan.md for yourself. Check it whenever you are uncertain. Have check boxes to mark things off when you have accomplished them. This will keep you on track.

Step 2: Elevate the plan to have all your work clearly defined before you start.

Step 3: Start.

Step 4: When you find issues, or learn something new about what needs to be done, edit the  Project_Plan.md to ensure the current step and future steps align with what you have learned. Also include what you learned and what changed in a summary so you can be clear about the evolution of the project at all times. When you test a version, write a summary of what that version is doing, with a few pros and cons about it’s performance, so you can later compare versions to see which is the best.

Step 5: Continue to go between work, test, check/update plan, repeat, until you have something that’s close enough to the intent and the goal conditions, that changes stop making any real improvements. If you have a couple of versions that are pretty close, and no obvious ways to improve it, that will do. I can check the versions then and we can discuss further if need be.


## Final Bare-Bones Local Conversational Creature Specification

## 1. Goal

Build a small, entirely local conversational companion that feels continuously present rather than like a conventional chatbot.

It is not intended to be highly intelligent.

Prioritize:

1. very low perceived latency;
2. natural conversational timing;
3. immediate interruption/barge-in;
4. persistent identity;
5. simple emotional state;
6. associative long-term memory;
7. continuous visible presence;
8. very short replies;
9. simple replaceable components;
10. easy configuration by the user.

Target system:

```text
Windows
RTX 4090 or better
```

The program should be understandable and maintainable by one developer.

Avoid unnecessary infrastructure.

Do not require:

```text
cloud APIs
authentication
Redis
PostgreSQL
LangChain
external vector databases
multi-user systems
agent frameworks
Docker unless genuinely necessary
```

Everything should operate locally.

---

# 2. Development Stages

## V1 — Creature Core

Build the entire conversational creature without neural video generation.

V1 contains:

```text
microphone
VAD
STT
local conversational LLM
local TTS
barge-in
thinking filler sounds
identity
emotion
long-term memory
sleep/consolidation
simple avatar
HTML/JavaScript frontend
```

V1 must be fully working before V2 begins.

---

## V2 — Video Avatar

Add:

```text
continuous idle video
+
MuseTalk talking video
+
crossfades between them
```

V2 must not require redesigning V1.

---

# 3. Recommended Core Stack

Use simple interchangeable components.

Recommended defaults:

```text
Backend:        Python
API:            FastAPI
Realtime:       WebSocket

Frontend:       HTML/CSS/JavaScript

VAD:            Silero VAD
STT:            Faster-Whisper
LLM:            Ollama
TTS:            Kokoro

Memory:         SQLite
Search:         SQLite FTS5

Subconscious:   very small local bounded-decision model
```

The subconscious model performs fast classification/ranking decisions similar to a Jev-style model.

It must:

- operate locally;
- receive a fixed list of choices;
- return structured results;
- be fast;
- not generate conversational prose.

The implementation may use whichever small open local model proves fastest and reliable.

---

# 4. Core Design Principle

The conversational LLM is **not the creature**.

The creature consists of:

```text
identity
+
persistent state
+
emotion
+
memory
+
timing
+
continuous behaviour
```

The main LLM merely generates what the creature says next.

Core states:

```text
IDLE
LISTENING
THINKING
SPEAKING
INTERRUPTED
SLEEPING
```

The visual system must continue running while:

```text
STT
LLM
TTS
memory retrieval
memory consolidation
avatar generation
```

are processing.

---

# 5. Suggested Structure

```text
little_friend/

    app.py
    config.yaml
    requirements.txt
    README.md

    character/
        identity.md
        avatar.png
        idle.mp4              # V2

    core/
        orchestrator.py
        state_machine.py
        subconscious.py
        memory.py
        conversation.py
        audio.py

    adapters/
        stt.py
        llm.py
        tts.py
        subconscious_model.py
        avatar_simple.py
        avatar_musetalk.py    # V2

    frontend/
        index.html
        app.js
        style.css

    runtime/
        conversation.jsonl
        archive.jsonl
        memory.sqlite
        state.json

    cache/
        filler_audio/
```

Keep files and classes small.

Do not introduce framework abstractions unless they materially simplify the program.

---

# 6. Identity

Character personality lives in:

```text
character/identity.md
```

Example:

```text
Mog is a small curious creature who enjoys keeping the user company.
Mog is affectionate, informal, playful and normally responds in one or two short sentences.
```

Changing this file should change the character without changing application code.

---

# 7. Main Configuration

Example:

```yaml
character:
  identity_file: character/identity.md
  avatar: character/avatar.png
  idle_video: character/idle.mp4

conversation:
  silence_endpoint_ms: 1000
  maximum_sentences: 2
  max_reply_tokens: 60
  sleep_after_seconds: 60

llm:
  backend: ollama
  model: qwen3.5:0.8b

stt:
  backend: faster-whisper

tts:
  backend: kokoro

subconscious:
  update_interval_ms: 500

emotion:
  default: neutral

  available:
    - neutral
    - happy
    - amused
    - affectionate
    - curious
    - excited
    - hopeful
    - proud
    - embarrassed
    - confused
    - worried
    - afraid
    - sad
    - lonely
    - hurt
    - jealous
    - betrayed
    - irritated
    - angry
    - furious
    - resentful
    - hateful

  intensity:
    - slightly
    - moderately
    - strongly
    - intensely

memory:
  candidate_count: 6
  recall_confidence_threshold: 0.70
  max_recalled_memories: 2

  categories:
    person:
      max_memories: 300

    place:
      max_memories: 150

    event:
      max_memories: 300

    concept:
      max_memories: 250

    process:
      max_memories: 150

    object:
      max_memories: 150
```

All emotion choices and memory categories must be user-configurable.

Do not hard-code an approved emotional vocabulary.

---

# 8. Listening

The microphone remains active continuously.

VAD identifies:

```text
speech started
speech continuing
speech stopped
```

A user turn ends after approximately:

```text
1000 ms silence
```

This value is configurable.

Where practical, STT should produce partial transcripts while the user is still speaking.

---

# 9. The Subconscious Loop

The subconscious process runs while the user is speaking.

It should be lightweight and speculative.

Recommended update interval:

```text
approximately 500 ms
```

Use debounce logic so it does not run on every individual word.

The subconscious answers three primary questions.

---

## 9.1 Emotion

Choose one configured emotion.

Example:

```text
sad
```

---

## 9.2 Intensity

Choose one:

```text
slightly
moderately
strongly
intensely
```

Example structured result:

```json
{
  "emotion": "sad",
  "intensity": "slightly"
}
```

Represent this to the main LLM as:

```text
slightly sad
```

For neutral, intensity may be ignored.

---

## 9.3 Memory Category

Choose one configured category or:

```text
none
```

Example:

```text
person
```

---

# 10. Emotion Persistence

Emotion must not reset to neutral after every turn.

Store:

```json
{
  "emotion": "sad",
  "intensity": "slightly"
}
```

The previous emotional state is supplied to the subconscious model when evaluating the next partial transcript.

The model may:

```text
retain the emotion
change the emotion
change its intensity
```

based on the developing conversation.

Avoid unnecessary rapid emotional switching.

For V1, emotion only needs to influence the main LLM prompt.

Later versions may also use emotion for:

```text
filler selection
voice style
avatar movement
facial expression
idle animation
```

---

# 11. Speculative Processing While the User Talks

Do not wait until speech ends to prepare context.

Conceptually:

```text
USER SPEAKING
      ↓
partial STT transcript
      ↓
subconscious model
      ├── emotion
      ├── intensity
      └── memory category
                    ↓
              memory search
                    ↓
             candidate memories
                    ↓
           subconscious scoring
```

As the partial transcript develops, these results may be refreshed.

When the user stops speaking, use the latest stable:

```text
emotion
intensity
memory results
```

This keeps these operations largely outside the response latency path.

---

# 12. Long-Term Memory Format

Every long-term memory should be extremely simple and human-readable.

Conceptually:

```json
{
  "memory_time": "2026-09-26T17:31:02.127",
  "category": "person",
  "memory": "Sarah told the user she plans to move back to Sydney next year.",
  "keywords": ["Sarah", "Sydney", "Moving"]
}
```

Rules:

### memory_time

Represents when this memory was:

```text
created
OR
most recently consciously recalled
```

There is intentionally only one meaningful timestamp.

A newly created memory receives:

```text
memory_time = NOW
```

When recalled into conscious context:

```text
memory_time = NOW
```

This treats recall as effectively refreshing the memory.

SQLite may use its own internal `rowid` or primary key.

Do not use `memory_time` as the actual database primary key if changing it would complicate updates.

---

### category

One configured memory category.

Example:

```text
person
```

---

### memory

Exactly one concise sentence.

Maximum:

```text
50 words
```

---

### keywords

A short list of useful retrieval hooks.

Example:

```json
["Sarah", "Sydney", "Moving"]
```

---

# 13. Memory Storage

Use SQLite.

Conceptual fields:

```text
internal_id
memory_time
category
memory
keywords
```

Create SQLite FTS5 search over:

```text
memory
keywords
```

No external vector database is required.

---

# 14. Memory Retrieval

Suppose the user says:

```text
"I was talking to Sarah again..."
```

The subconscious model determines:

```text
memory category = person
```

Search only:

```text
category = person
```

using the current transcript.

Retrieve up to:

```text
memory.candidate_count
```

For example:

```text
6 candidate memories
```

These are only candidates.

They are **not automatically placed in the main LLM context**.

---

# 15. Memory Relevance Scoring

Give the candidate memories and current conversation context to the local subconscious model.

Score each memory for:

> How likely is this memory to naturally come into the friend's mind during this conversation?

Example result:

```json
{
  "memories": [
    {
      "candidate": 1,
      "confidence": 0.94
    },
    {
      "candidate": 2,
      "confidence": 0.81
    },
    {
      "candidate": 3,
      "confidence": 0.63
    },
    {
      "candidate": 4,
      "confidence": 0.21
    }
  ]
}
```

Normal program logic then applies:

```text
recall_confidence_threshold
```

and:

```text
max_recalled_memories
```

Do not ask another LLM to make this decision.

---

# 16. Recall Configuration

These two settings intentionally control different aspects of the creature's personality.

Example:

```yaml
recall_confidence_threshold: 0.70
max_recalled_memories: 2
```

A memory enters conscious context only if:

```text
confidence >= threshold
```

Then keep only the highest scoring memories up to:

```text
max_recalled_memories
```

Examples:

### Present-focused character

```yaml
recall_confidence_threshold: 0.90
max_recalled_memories: 1
```

The creature rarely thinks about the past.

### Normal associative character

```yaml
recall_confidence_threshold: 0.70
max_recalled_memories: 2
```

### Highly nostalgic / past-oriented character

```yaml
recall_confidence_threshold: 0.35
max_recalled_memories: 5
```

The creature frequently remembers related things.

These settings should remain user-configurable.

---

# 17. Memory Recall Refresh

Only memories that actually enter the main LLM context count as recalled.

For every recalled memory:

```text
memory_time = NOW
```

Candidate memories that are retrieved but rejected do not get refreshed.

This means commonly remembered memories naturally survive longer.

---

# 18. Main LLM Context

Once the user stops speaking, the main conversational LLM receives approximately:

```text
IDENTITY
{identity.md}

CURRENT EMOTION
slightly sad

RELEVANT MEMORIES
- Sarah told the user she plans to move back to Sydney next year.
- Sarah is the user's old university friend.

RECENT CONVERSATION
...

USER
...
```

If no memories pass the confidence threshold:

```text
RELEVANT MEMORIES
None
```

The entire historical conversation must not be included.

---

# 19. Conversational Response Style

The creature should usually respond with:

```text
one sentence
```

Occasionally:

```text
two sentences
```

Default maximum:

```text
40–60 tokens
```

System instructions should approximately say:

```text
Stay consistent with the supplied identity.

Speak naturally and casually.

Usually answer in one short sentence.
Use two sentences only when useful.

Do not produce long explanations unless explicitly asked.

Respond as a companion, not as a general-purpose assistant, unless the user specifically asks for information.
```

---

# 20. Thinking Fillers

The moment the user turn ends:

```text
state = THINKING
```

Immediately play a cached filler sound.

Examples:

```text
Hmm...
Mmm...
Umm...
Uh...
Ah...
```

Fillers are owned by the harness.

Do not ask the conversational LLM to generate them.

Pre-generate filler audio in the selected TTS voice and keep it cached.

Avoid obvious repetition.

---

# 21. Transition to Speech

The subconscious context should usually already be available.

Therefore:

```text
user stops
      ↓
filler begins
      ↓
main LLM generation begins
      ↓
TTS begins as soon as usable text exists
      ↓
response audio becomes ready
      ↓
filler fades out
      ↓
response fades in
```

Recommended filler-to-response audio transition:

```text
50–150 ms
```

There should not be an obvious silent gap.

---

# 22. Interruption / Barge-In

This is a core requirement.

If genuine human speech begins while the creature is speaking:

```text
fade speech audio rapidly
cancel queued TTS
cancel remaining LLM generation if practical
invalidate current turn
state = LISTENING
```

Use a monotonically increasing:

```text
turn_id
```

Every asynchronous task belongs to a turn.

Example:

```python
if task.turn_id != current_turn_id:
    return
```

Any stale result must be discarded.

Interrupted responses must never unexpectedly resume.

---

# 23. V1 Avatar

V1 uses:

```text
character/avatar.png
```

Keep it continuously visible.

Simple procedural states:

```text
IDLE
slow breathing/sway

LISTENING
small attentive movement

THINKING
gentle movement

SPEAKING
movement influenced by audio amplitude

SLEEPING
slower/dimmer movement
```

No neural video generation is required in V1.

The avatar should work with an ordinary PNG/JPEG.

---

# 24. Conversation Storage

Store current conversation as append-only JSONL:

```text
runtime/conversation.jsonl
```

Example:

```json
{"role":"user","text":"How are you?","timestamp":"..."}
{"role":"assistant","text":"Pretty good. I'm glad you're here.","timestamp":"..."}
```

Do not continuously rewrite the entire conversation file.

---

# 25. Sleep

After approximately:

```text
60 seconds of inactivity
```

enter:

```text
SLEEPING
```

Sleeping performs background maintenance.

If the user begins speaking:

```text
SLEEPING → LISTENING
```

immediately.

Memory consolidation must not block conversation.

---

# 26. Creating Long-Term Memories

During sleep, take completed conversation material and ask a local model to extract durable memories.

For each candidate memory produce:

```json
{
  "category": "person",
  "memory": "Sarah told the user she plans to move back to Sydney next year.",
  "keywords": ["Sarah", "Sydney", "Moving"]
}
```

Rules:

```text
one sentence
under 50 words
one configured category
short keyword list
```

Assign:

```text
memory_time = NOW
```

when stored.

Do not store every conversational detail.

Only preserve information likely to be useful again.

---

# 27. Memory Deduplication

Before creating a new memory:

1. search the same category;
2. retrieve a small number of similar existing memories;
3. determine whether the new candidate is:
   - duplicate;
   - update;
   - genuinely new.

Keep this process lightweight.

Do not build a complex knowledge graph.

---

# 28. Forgetting

Every memory category has:

```text
max_memories
```

Example:

```yaml
person:
  max_memories: 300
```

When the category exceeds its maximum:

```text
sort by memory_time ascending
```

and delete the oldest memories until the category is back under its limit.

Because recall refreshes `memory_time`, frequently recalled memories naturally survive longer.

This means forgetting requires only one meaningful field:

```text
memory_time
```

No separate:

```text
created_at
last_recalled
recall_count
```

are required for the bare-bones version.

---

# 29. Archive

Recent raw conversation lives in:

```text
runtime/conversation.jsonl
```

During sleep:

1. summarise completed old conversation;
2. write the summary to:

```text
runtime/archive.jsonl
```

3. extract useful long-term memories;
4. trim old raw turns from active conversational context.

The archive is not searched during normal V1 memory recall.

The normal memory hierarchy is:

```text
RECENT CONVERSATION
        ↓
LONG-TERM MEMORY
        ↓
ARCHIVE
```

Only the first two participate in ordinary conversation.

---

# 30. V2 — Video Avatar

Begin only after V1 is stable.

Add:

```text
character/idle.mp4
```

and:

```text
MuseTalk
```

Keep V1's simple avatar as a fallback.

---

# 31. V2 Visual Architecture

Use two persistent visual layers.

## Layer 1 — Idle

```text
idle.mp4
```

This:

- loops continuously;
- remains playing at all times;
- never resets when speech begins;
- sits underneath the talking layer.

Typical idle video:

```text
5–15 seconds
```

with subtle:

```text
breathing
blinking
head movement
posture shift
hair/clothing motion
```

---

## Layer 2 — Talking

MuseTalk output appears above the idle layer.

Normally:

```text
talking opacity = 0
```

During speech:

```text
talking opacity = 1
```

The idle video continues underneath.

---

# 32. V2 Transition Into Speech

Do not reveal talking animation before enough frames exist for smooth playback.

Sequence:

```text
response audio ready
      ↓
MuseTalk begins
      ↓
initial talking frames buffered
      ↓
talking playback ready
      ↓
crossfade into talking layer
```

Recommended visual dissolve:

```text
approximately 200 ms
```

Avoid:

```text
black frames
frozen frames
visible renderer resets
```

---

# 33. V2 Return to Idle

When speech ends:

```text
talking layer opacity:
1 → 0
```

over approximately:

```text
200 ms
```

The idle animation is immediately visible underneath because it never stopped.

Do not restart `idle.mp4`.

---

# 34. V2 Interruption

When the human interrupts:

### Audio

Fade/stop speech rapidly:

```text
approximately 30–80 ms
```

### Video

Dissolve the talking layer back to idle:

```text
approximately 150–250 ms
```

Default:

```text
200 ms
```

Immediately invalidate all talking frames associated with the old `turn_id`.

Stale frames must never resume.

---

# 35. V2 Fallbacks

If:

```text
idle.mp4
```

does not exist:

use the V1 procedural avatar underneath instead.

If MuseTalk cannot animate the supplied image:

fall back to V1/simple avatar mode.

The application must continue working.

---

# 36. V1 Definition of Done

V1 is complete only when the actual running application can:

1. launch successfully;
2. open the browser frontend;
3. display the avatar continuously;
4. keep the microphone active;
5. detect speech;
6. transcribe speech;
7. produce partial transcripts where practical;
8. run subconscious emotion classification while the user speaks;
9. classify emotional intensity;
10. classify likely memory category;
11. search that category while the user speaks;
12. retrieve configurable memory candidates;
13. score their relevance;
14. apply the configurable confidence threshold;
15. apply the configurable maximum recalled-memory limit;
16. finish the user turn after approximately one second silence;
17. immediately play a filler sound;
18. supply current emotion to the main LLM;
19. supply recalled memories to the main LLM;
20. generate a short conversational response;
21. synthesise speech;
22. crossfade filler into speech;
23. allow the human to interrupt;
24. prevent interrupted output from returning;
25. persist conversations;
26. persist memories;
27. refresh `memory_time` when a memory is consciously recalled;
28. create new memories during sleep;
29. deduplicate/update memories;
30. enforce per-category memory limits;
31. forget oldest `memory_time` entries when over capacity;
32. create conversation archive summaries;
33. allow emotion vocabulary to be changed through configuration;
34. allow memory categories and capacity to be changed through configuration;
35. allow recall threshold and maximum recalled memories to be changed through configuration;
36. allow LLM/STT/TTS models to be replaced without redesigning the application.

Do not declare completion based only on unit tests.

Run and test the complete interaction loop.

---

# 37. V2 Definition of Done

V2 is complete when:

1. all V1 behaviour still works;
2. `idle.mp4` loops continuously;
3. idle video does not reset when speech starts;
4. MuseTalk produces talking animation;
5. initial talking frames are buffered;
6. idle → talking uses approximately 200 ms dissolve;
7. talking → idle uses approximately 200 ms dissolve;
8. idle animation continues underneath talking;
9. speech and talking animation remain synchronized;
10. interruption stops audio almost immediately;
11. interruption dissolves the talking layer back to idle;
12. old generated frames never return;
13. missing idle video falls back safely;
14. incompatible avatar images fall back safely;
15. switching avatar backend does not alter the conversation engine.

---

# 38. Performance Priorities

Optimize in this order:

```text
1. immediate acknowledgement
2. reliable interruption
3. fast first speech
4. continuous visual presence
5. conversational continuity
6. useful memory
7. emotional continuity
8. avatar quality
9. raw model intelligence
```

A tiny model responding naturally and quickly is preferable to a much smarter model that delays the conversation.

---

# 39. Non-Goals

Do not initially add:

```text
web browsing
general agent capabilities
computer control
tool calling
multi-user accounts
cloud synchronization
complex emotion simulation
vector databases
massive context windows
continuous neural idle generation
complex knowledge graphs
autonomous task execution
```

The objective is a **small conversational friend**.

---

# 40. Coding-Agent Instructions

Work autonomously toward the current milestone.

Do not stop after:

```text
planning
creating scaffolding
writing TODOs
passing isolated tests
```

Continue:

```text
implement
run
test
inspect errors
repair
repeat
```

until the milestone works end-to-end.

Use existing open-source implementations where useful rather than unnecessarily reinventing solved infrastructure.

Prefer the simplest working implementation.

Do not add architecture for hypothetical future requirements.

The goal is:

> **a running little friend, not an impressive codebase.**

---

# V1 Coding-Agent Goal

Build and run Little Friend V1 according to this specification.

The finished application must provide continuous local voice conversation, partial speech processing, a fast local subconscious classifier for emotion/intensity/memory routing, configurable associative memory, a tiny local conversational LLM, local TTS, thinking fillers, immediate barge-in, sleep-time memory consolidation, simple forgetting, persistent identity, and a continuously visible simple avatar.

Continue implementing, running, testing and repairing until every V1 acceptance criterion works end-to-end.

---

# V2 Coding-Agent Goal

Starting from the completed V1, add the neural video-avatar system without redesigning the working conversation architecture.

Use a continuously looping idle video as the persistent base visual layer. Generate talking animation through MuseTalk above that layer, buffer initial frames, dissolve into talking over approximately 200 ms, and dissolve back to the still-running idle layer when speech ends or is interrupted.

Speech interruption must remain nearly immediate and stale audio/video must never resume.

Continue implementing, running, testing and repairing until every V2 acceptance criterion works end-to-end.