# FriendAlly — Project Plan

"Your little local friend." Source of intent: `FriendAlly-Spec.md` (guide, not law).

**End product (user's words):** upload an image, set the identity and other settings (incl. voice),
start it up, and start talking. Cute, life-like, simple, local, easily customised.

## Key decisions (and why)

| Area | Choice | Why |
|---|---|---|
| Python | 3.12 venv in `.venv` (via `uv`) | Kokoro requires Python < 3.13; system Python is 3.14 |
| Backend | FastAPI + one WebSocket | Spec default, tiny |
| Frontend | Plain HTML/CSS/JS, served by FastAPI; opened in Edge `--app` mode (frameless window, own profile) | No build step; browser gives mic echo-cancellation + Web Audio fades for free |
| Mic capture | Browser `getUserMedia` → AudioWorklet (16 kHz ctx) → 512-sample int16 frames over WS | Headset for now (user decision) |
| Playback | Browser Web Audio (fillers cached client-side, crossfades, amplitude drives avatar) | Fades/barge-in trivial in Web Audio |
| VAD | Silero VAD (pip `silero-vad`) on the server | Spec default, proven |
| STT | **Ollama `frozenlab/qwen3-asr:0.6b`** (default); faster-whisper adapter switchable | Already downloaded, 113 ms warm, accurate |
| LLM | Ollama `qwen3.5:0.8b` (`think: false`) | Already pulled; swap in settings |
| Subconscious | Ollama `qwen3.5:4b` with JSON-schema enums from config | Bounded choices; 4b judges emotion much better than 0.8b at ~750 ms |
| Sleep model | `qwen3.5:4b` | Memory extraction/summaries need a bit more brain; off the latency path |
| TTS | Kokoro 82M, `af_heart` (female, US) | 93 ms for 3.75 s of speech warm; voice selectable in settings |
| Memory | SQLite + FTS5 | Spec |
| Hardware | Dev on RTX 3060 12 GB (uses ~5-7 GB); target 4090 later | |

## Architecture

```
browser (index.html/app.js)            server (app.py)
 mic 16k int16 frames  ── WS binary ──▶ orchestrator ─▶ VAD (silero)
                                           │ speech start → LISTENING (barge-in if SPEAKING/THINKING)
                                           │ every ~500ms while speaking → partial STT → subconscious
                                           │      (emotion, intensity, category → FTS search → scoring)
                                           │ 1000ms silence → final STT → THINKING
 filler plays instantly ◀── "thinking" ────┤
 audio chunks queued   ◀── "audio" (turn_id) ── LLM stream → sentence split → Kokoro TTS
 filler crossfades out, speech in          │
 "playback_done"       ── WS json ───────▶ │ → IDLE; 60s idle → SLEEPING → consolidation
```
Every async task carries `turn_id`; stale results are dropped on both server and browser.
If the user resumes talking while we're still THINKING (nothing spoken yet), the two utterances are
merged into one turn (audio carried over) instead of answering half a sentence.

## Stage A — Talking friend (core loop)
- [x] Environment: uv, Python 3.12 venv, git init
- [x] Install torch (CUDA), kokoro, faster-whisper, silero-vad, fastapi, etc. (+ pip in venv for spaCy model)
- [x] Verify each part standalone: Ollama chat, Kokoro TTS, Silero VAD, qwen3-asr via Ollama
- [x] config.yaml + character/identity.md + avatar image
- [x] Adapters: stt.py, llm.py, tts.py, vad.py
- [x] Orchestrator: VAD turn detection, partial transcripts, final STT, LLM stream, sentence TTS, turn_id, barge-in
- [x] Frontend: mic worklet, WS, audio queue, filler playback + crossfade, procedural avatar states, captions
- [x] Filler audio pre-generated in the selected voice (cache/filler_audio/<voice>_<speed>/)
- [x] Launcher `start.bat` (starts server, opens Edge app window) + `setup.bat`
- [x] End-to-end test automated (`tests/e2e.py`: synthetic voice over WS)
- [ ] **User test with real mic + headset** ← next

## Stage B — Identity, emotion, persistence
- [x] identity.md in system prompt; response style rules; max tokens/sentences
- [x] Subconscious: emotion + intensity with previous state, JSON-schema enums from config, debounce
- [x] Emotion persisted in runtime/state.json, fed to LLM; emotion tints avatar glow
- [x] conversation.jsonl append-only; recent-turn context only
- [x] Settings page: name, identity, avatar upload, voice + speed + preview, models, STT, emotions, categories, recall settings, memory list

## Stage C — Memory & sleep
- [x] memory.py: SQLite table + FTS5 (memory, keywords), category filter
- [x] Subconscious memory category while speaking → candidate search → confidence scoring
- [x] Threshold + max recalled; recalled memories refresh memory_time
- [x] SLEEPING after 60 s idle; wake instantly on speech (sleep work cancelled on wake)
- [x] Consolidation: extract memories (JSON schema), dedupe (duplicate/update/new), enforce max_memories
- [x] Archive summaries → runtime/archive.jsonl; trim conversation.jsonl
- [ ] Full V1 Definition-of-Done walkthrough with the user (spec §36)

## Later / optional
- [ ] Faster "Jev-style" subconscious model if Ollama is too slow
- [ ] R2T2 streaming STT (Linux-only today — would need WSL/Docker)
- [ ] More life in the photo avatar (blinks / mouth via face landmarks?)
- [ ] Emotion → filler choice, voice speed
- [ ] V2: idle.mp4 + MuseTalk

## Learnings / change log
- 2026-09-27: Kokoro needs Python ≤3.12 → project venv uses 3.12 via uv. R2T2 is Linux/vLLM only → deferred.
  qwen3-asr on Ollama takes base64 16 kHz WAV in `images`, returns `language X<asr_text>text`; no streaming.
- 2026-09-27: Tested qwen3-asr via Ollama 0.34: works; 0.6b = 113 ms warm, 1.7b = 169 ms, perfect transcript
  of a test sentence. → Default STT is now `ollama-asr` (no extra downloads). Partials = re-transcribe the
  growing buffer every 500 ms. faster-whisper kept as a switchable adapter.
- 2026-09-27: qwen3.5:0.8b warm reply ≈ 130 ms; JSON-schema classification ≈ 450-650 ms.
- 2026-09-27: Internet briefly dropped to ~80 KB/s and the torch download stalled; uv retried by itself.
- 2026-09-27: misaki (Kokoro G2P) downloads spaCy `en_core_web_sm` via pip on first run → pip added to venv.
- 2026-09-27: First real qwen3-asr inference took 14 s even after warming with silence → warm-up now uses
  real synthesized speech. First turn went 15 s → 2.2 s.
- 2026-09-27: Emotion was stuck on "neutral" with both models because the prompt said "keep the current
  emotion". Rewrote: react like a friend; keep previous mood only if words carry no feeling. 0.8b then
  over-reacts ("bus was on time" = strongly excited); 4b is sensible → subconscious uses 4b.
- 2026-09-27: The Claude desktop app is sandboxed (MSIX): anything it writes under AppData is redirected to a
  private copy, so the uv-installed Python was invisible to the user's shell (`No Python at ...`). Fix: base
  Python lives in `C:\FriendAlly\.python` (UV_PYTHON_INSTALL_DIR). Keep all runtime deps inside the project.
- 2026-09-27: Saving settings rewrites config.yaml without comments (PyYAML). Acceptable; README documents it.

## Version log

### v0.1 — first full loop (2026-09-27)
What it does: everything in Stages A–C, tested end-to-end with a synthetic voice over the WebSocket
(`tests/e2e.py`), plus typed chat + settings save checked in the real browser page.
Measured (RTX 3060): startup 11–23 s; filler starts ~0.1–0.3 s after the 1 s silence endpoint; first
spoken reply 0.6–0.9 s after end of speech when the subconscious already ran during speech, ~2–2.7 s for
short utterances (final subconscious pass + memory scoring on the 4b); barge-in fires ~0.25 s
(min_speech_ms) after speech onset, no stale audio.
Pros: fast, genuinely continuous (fillers, barge-in, turn merge), mood carries over, memory round-trip works.
Cons: 0.8b replies are often odd/off-topic (expected); avatar is a gently moving photo only (no mouth/eyes);
short utterances pay the subconscious cost at end of turn; not yet tested with a real mic.

### v0.2 — trace log + memory fixes (2026-09-27)
Changes: full pipeline trace (runtime/trace/*.log + .jsonl); memory search uses the last 100 words, searches the
routed category AND all categories (category = hint, not gate), porter stemming, conversational stopwords;
recalled memories repeated right next to the user message; dedup checks across categories; fillers cached
by text (editing them used to replay old audio); filler list replaced with words Kokoro says correctly.
Evidence: trace showed "where was the cat" routed to *place* (0 hits) while the memory was filed as *event*.
With the fix, on the user's real memory DB: cat / fishing / best friend questions all answered correctly.
Latency (4b as main + subconscious): end of turn -> first audio ~2.9-3.5 s (STT 0.4 + classify 1.0 +
score 0.4 + LLM first token 0.6 + TTS 0.15). The final subconscious pass is the biggest cost.
Pros: memory now actually works end to end; every step is inspectable.
Cons: Kokoro has no emotion control and cannot produce wordless hums (verified by ASR round-trip:
"Hmm..." -> "Emerald", "Mmm..." -> "Matt"); decision pending on an expressive TTS.

### v0.3 — rolling summary, awake memory saving, sleep = tidy-up (2026-09-28)
Design (from user): the main LLM sees the last N messages (`conversation.recent_turns`). Right after Mog
finishes speaking, messages that scrolled out of that window are processed (core/forgetting_window.py):
(1) a rolling PAST CONVERSATION SUMMARY (<= 200 words, in the prompt) is adjusted if they mattered;
(2) crucial facts go straight into long-term memory. Sleep (core/sleep.py) no longer creates memories: it
tidies them — for each untidied memory (last `sleep.review_hours`, `sleep.review_batch` at a time) it
searches related memories and keeps / rewrites / merges (newer info wins). memory_time is untouched by
tidying (merge keeps the newer time). conversation.jsonl stays append-only; sleep moves processed lines to
runtime/conversation_archive.jsonl. Summaries are archived to runtime/archive.jsonl.
Also: first-person rule (no "Mog" in third person; memories shown to the LLM as "you"); continuous
single-word fillers every 1-1.5 s while thinking (configurable); settings STT validation; newest window
wins the microphone (two open windows used to mix audio and break speech detection); duplicate reply
logging fixed when interrupted during the last words.
Found by trace + tests on a copy of the user's data:
- "Anything crucial?" made the 4b answer "nothing" even for "I adopted a kitten named Pepper". Fixed by
  list-every-fact-then-judge (6/6 on a check set: tests/window_memory_prompt.py).
- Extractor saved Mog's own confused lines as facts ("Pepper was born in Perth") -> now only the user's
  lines are given to it.
- Sleep merged unrelated memories (bike + coffee) and once overwrote the kitten memory with Emma's move.
  Guard: merges must share a subject and the merged text must keep >= 60% of BOTH memories' subject words.
Result: 3 correct facts saved awake, 5 good merges, 3 bad merges refused, Emma corrected to Melbourne,
both recall questions answered from memory after sleep.
Pros: memory now self-corrects; summary keeps older context; every decision visible in the trace.
Cons: 4b reply quality is still silly at times; summary tends to copy lines verbatim; TTS emotion pending.

### v0.4 — Qwen3-TTS emotional voice (2026-09-28)
User picked Qwen3-TTS VoiceDesign in the bake-off ("Kokoro has zero emotion and is SO robotic").
Integration: faster-qwen3-tts (CUDA graphs, streaming ~0.64 s chunks) in the main venv; voice = a plain-words
description (Settings) + an emotion direction per sentence built from the subconscious emotion
("strongly sad" -> "Speak in a very sad, with a heavy, tearful voice and slower pace tone."). Barge-in stops
generation between chunks. Fillers regenerated as real hums ("Hmm...", "Mmm...", "Um...") in the same voice.
Kokoro stays as a selectable light fallback.
Key learning: first benchmark was 2.4x SLOWER than real time; cause was VRAM overflow (Ollama had the 4b,
both qwen3-asr models and 16K contexts loaded -> Windows spilled to system RAM; GPU at 65 W of 170 W).
With TTS alone: first audio ~420 ms, 1.8x faster than real time. Fix: pin num_ctx (LLM 4096, ASR 2048,
same num_ctx on every call so Ollama never reloads), only one ASR loaded. Total ~10.5 of 12 GB.
Dependency gotcha: faster-qwen3-tts needs transformers 5.x + qwen-tts-hf (a fork that overwrites the
original qwen-tts package files); transformers 5.17 breaks it (MimiConfig.rope_theta) -> pinned 5.15.1.
Kokoro still works on 5.15.1.
Measured live (3060): end of speech -> first word 2.5-4.3 s (STT ~0.4, subconscious ~1-1.5, LLM first
sentence ~0.6, TTS first chunk ~0.45); fillers cover it. Streaming stays ahead of playback (no gaps).
Also: grammar-safe first-person rewrite ("Mog is so proud" -> "I'm so proud").
Pros: genuinely emotional voice, real hums, same app latency class. Cons: voice timbre can drift slightly
between sentences (VoiceDesign re-imagines the voice each call); ~4.5 GB VRAM; 4b replies still odd at times.
Next: avatar video (V2).

### v0.4.1 (2026-09-29)
Voice switched back to Kokoro while the avatar is built (VRAM: Qwen3-TTS + LLM + ASR = 10.5 of 12 GB leaves no room
for an avatar model on the 3060; Qwen + avatar to be tested on the 4090). Per-engine filler lists (Kokoro can't hum).
'Start fresh' (Settings) moves memories/conversation/summary/mood to the friend's own data/old_<date>/ folder (no deletion; it goes with the friend).
With no memories and no summary Mog is told she has just met the user (she used to bluff a shared past).
User feedback on v0.4: emotion 'blew me away'; fillers and response time good; slight voice change between
sentences acceptable. Memories felt wrong only because they were test fiction; real-life testing later.

### v0.5 — Friends (2026-09-29)
User idea: several characters, 'like choosing which friend to call'. characters/<id>/ holds character.yaml (name,
voice, fillers, emotions, memory personality), identity.md, avatar.*, data/ (memories, conversation, summary,
mood). config.yaml keeps shared settings + active_character; a friend's settings are layered over them and
the Settings page splits them back on save. First start migrates the existing Mog + runtime data into
characters/mog. Switching: stop current turn/sleep, swap data + voice + fillers. 'Start fresh' now per friend.
Tested on a copy: migration, create Luna, talk (knows nothing), switch back (Mog remembers Emma), per-friend
voice/recall saved separately, shared VAD applied to both.

### v0.6 — V2 layer 1: idle video (2026-09-29)
Window plays characters/<id>/idle.mp4 on a loop if present (never restarts; photo fallback). Idle videos are made
by a separate module, avatar_studio/make_idle.py, in its own venv (.venv-video): LTX-Video 2B 0.9.8 distilled
(diffusers LTXConditionPipeline), photo = first AND last keyframe -> loops; last frames blended into frame 0.
User's design: one take at a time with Redo / Keep (instead of 3 variants); portrait 288x512 (multiples of 32;
'hips to head' photo advised). The app frees the GPU (Ollama models, Qwen voice) while the generator runs,
then restores. T5 prompt encoding cached so Redo only runs the video model. Models (~16 GB) via
download_video_models.bat. Plumbing tested (job, progress, clean error); real generation pending download.
Next: layer 2 (MuseTalk talking mouth on the idle frames), likely best on the 4090.
Real test (3060): first take 28 s (T5 load + encode 12 s, video ~5 s); Redo 16-18 s end to end via the app.
Identity kept (glasses, hair, jacket), mouth closed, subtle head/posture motion, loop seam ~1% mean diff.
Needed protobuf + tiktoken for T5Tokenizer under transformers 5.17. GPU freed/restored correctly.

### v0.6.1 — studio quality settings (2026-09-29)
User: aim for 1-3 min of quality instead of ~10 s; wants Steps/CFG, editable prompt, Reset to defaults.
Generator: --negative/--steps/--cfg/--seconds/--seed; CPU offload so the transformer leaves the GPU before the
tiled VAE decode (peak 6.7-7.4 GB). Benchmark (3060, same seed): 480x832x5s 8 steps cfg1 33 s (sharp, stiff);
20 steps 54 s (blinks); 20 steps + cfg 3 + negative ~90-100 s (most natural) -> new default; 544x960x6s 8 steps
47 s (stiffest). Settings per friend (character.idle), saved on Make so Redo reuses them; seed field + 'use last
seed'; live time estimate; Reset to defaults. Tested end to end via the Settings page (90 s take).

### v0.7 — V2 layer 2: lip-sync (2026-09-30)
MuseTalk 1.5 worker (avatar_studio/lipsync_worker.py, video venv, local WebSocket). Changes vs MuseTalk demo:
face-alignment 68-pt landmarks instead of mmpose/DWPose (no mmcv on Windows; same iBUG layout, only 5 points used),
no ping-pong (frame numbers match the browser's looping idle.mp4), audio from memory, face box detected once.
Per-friend prep cached in characters/<id>/lipsync (masks stored per frame: sizes vary).
Timing: browser schedules the first chunk 0.5 s ahead and tells the app which idle frame will be on screen; the worker
generates frames from that index; browser draws them against the audio clock on a canvas over the video (200 ms
CSS dissolve), drops frames >120 ms late, idle shows through if frames lag; barge-in cancels the turn in the worker.
Performance (3060): full SD VAE decode 42 ms/frame -> 15 fps (too slow). TAESD tiny decoder 3.4 ms/frame, mean diff
~4/255 on the face -> ~40 fps end to end (UNet 13 ms, blend 4.6, JPEG 2.9). First real sentence was 19 fps until a
silent warm-up pass through the real path was added at load; now 38-40 fps, first frame 0.18 s.
In-app test: 246/246 frames drawn, talking layer visible for the whole utterance.
Gotchas: torch>=2.6 weights_only vs legacy face-parsing .pth (allowed only while loading those files);
face-alignment torch.compile needs Triton (compile=False). User idea kept as fallback: send only the face patch and
blend in the browser (saves ~8 ms/frame CPU; risk of edge seams if the video clock drifts).
- 2026-09-30: User saw no lip movement: an orphaned worker from an earlier run (app console closed, child kept
  running) held port 8766, so the new worker died on bind. Fixes: worker watches the app's PID via a Windows process
  handle and exits with it (reading stdin in a thread froze the worker: other code checking stdin blocks on Windows);
  app kills leftover lipsync_worker.py processes before starting; window shows 'preparing lips N%'.
  Verified: stray worker cleared, first message 206 frames drawn, lips shown for the whole utterance, worker exits
  within seconds when the app is killed.

### v0.7.1 — lip-sync timing (2026-10-01)
User: 'sort of works, not really synced; lips only start after ~1 min'. Findings from the user's trace: worker became
ready 24 s after the app (started after the other models); frames were generated on time (35-39 fps).
Measured with isolated 'Pah!' syllables: MuseTalk's mouth moves ~150 ms (100-240 ms) AFTER its audio.
Fixes: worker starts in parallel and the window only opens once lips are ready; frames shown 150 ms earlier
(Settings slider 'Lip timing', config lipsync.offset_ms) + audio outputLatency compensation (wired headset ~40 ms);
every sentence gets at least lipLead of generation time before it plays (late sentence = small pause, never
unsynced); lipLead adapts to the measured first-frame latency (~0.25 s -> lead ~0.65 s). Verified: 343/343 and
259/259 frames drawn. Ideas noted for later (user): LTX-2 quantised audio+video generation replacing TTS on the 4090;
pre-rendered clips per state (thinking, moods); anime/stylised characters (landmark detector may not find the face).

### v0.7.2 — thinking sounds move the lips; mic at startup (2026-10-01)
User: 'she makes sounds as she thinks but her lips don't move'; 'she doesn't listen at the start until I click the gear
and back'. Thinking sounds now go through lip-sync: the browser schedules each filler lipLead ahead and asks for its
frames (lip_filler). First version was too slow (0.84 s for 10 frames) because fillers play while the LLM is busy on the
GPU; fix: the worker pre-generates each filler's mouth once when a face loads (prime) and later only blends it onto the
current idle frame (CPU, ~110 fps; 11/11 frames drawn). Mic: a window opened without a click can leave audio contexts
suspended (autoplay rules) -> no mic frames; now the mic context is resumed explicitly, any click/key resumes, a
'Click anywhere so I can hear you' overlay appears if no audio arrives in 2.5 s, and MIC state/errors go to the trace.
(Mic itself can't be exercised in the dev browser pane: it blocks microphones -> logged as NotAllowedError.)

### v0.8 — conversation quality: memories as background, dated notes (2026-10-01)
User: "she feels compelled to talk about the memories" -> use them only if crucial for an organic, human reply.
Method: tests/conversation_eval.py (15 scripted turns: small talk, emotional moment, a topic that leaves the window,
direct memory questions) on a snapshot of the user's Mog; transcripts in runtime_test/convo_eval_*.md.
Baseline problems: forced memory injection next to every message ("today was long" -> cat stuck in a tree); stale
topics from a 200-word play-by-play summary (exam, red bike, "French press noodles"); summary grammar broken by name
swapping ("you supports"); the sister memory was missed because FTS turned "sister's" into the phrase "sister s".
Fixes: the user's wording for memory use (background; bring up only if genuinely important, else react to the
moment and emotion); memories placed next to the message only when the subconscious says the user asks to remember;
relevance-based memory scoring; possessive-safe search; the rolling paragraph replaced by up to 8 dated notes (the
model only adds new / removes finished notes, so no compounding rewrites), shown with relative age; ordinary notes
expire after 48 h, important ones after 14 days; a "you've just come back" note when the last message is >2 h old.
Result (v4): no stale topics, no forced memories, memory questions correct, out-of-window boss story recalled,
emotional continuity. Remaining: the 4b sometimes embellishes; the user's memory store has pre-guard junk
(Start fresh); recent_turns=5 is very short (recommend ~16).


### v0.8.1 — one copy at a time (2026-10-01)
Problem: the user's lips stopped working and the app started with the photo only. Cause: a test server (eval copy,
lip-sync off, no idle video) was left running on port 8765 because the PowerShell command that should have stopped
it failed to parse. start.bat then failed to bind (Errno 10048) but the window opened anyway and talked to the test
copy; the user's new idle video and chat were saved into that copy.
Fixes: app.py checks the port before loading anything and exits with "FriendAlly is already running"; test configs
use ports 8775 (server) / 8776 (lip-sync); tests/e2e.py and tests/conversation_eval.py read FRIENDALLY_PORT.
Learning: always confirm test servers are stopped (check the port) after testing; never share the user's ports.

### v0.8.2 — lips that stop moving; GPU memory after closing (2026-10-01)
Report: lips sometimes moved for one sentence and not the next, or not at all for a whole reply; 6 GB of GPU
memory still used after closing.
Trace: some chunks took 27-31 s instead of ~2 s (1-4 fps instead of ~38), and the worker still finished those
chunks after their reply was over, so the next replies queued behind them (turn 8: frames arrived after she had
finished talking). Could not reproduce: headless and with a real browser window, 12 replies all ran at ~38 fps
with every frame shown (GPU memory 10.4 of 12 GB: chat model 3.9, lip worker 3.1, ASR 1.8, app/Kokoro 1.0).
Face prep for a new idle video does not raise the worker's memory (2.7 GB).
Fixes: the worker drops work for any turn older than the newest request ("newest turn wins"), so one slow chunk
can't wreck the following replies; the trace now splits each chunk into generating / waiting to send / queued;
the browser logs LIP-STATS per sentence (frames received, too late, shown); core/exit_cleanup.py waits for the
app to end (however it ends) and unloads our Ollama models; Ollama had kept them loaded forever.
Next: the new trace from the user's machine says whether slow chunks are the GPU (generating) or the window
(waiting to send).

### v0.9 — idle video library, studio settings kept, mouth colour, the real cause of slow lips (2026-10-01)
User: the studio prompt kept getting wiped; wants to load their own idle videos (made on the 4090) and switch
between saved ones; MuseTalk's mouth looks darker / more saturated / redder than the video.
- Prompt wiped: the settings page loads the friend's config once; pressing Save later sent that stale copy back and
  overwrote the studio settings saved by Make. Fix: studio settings autosave as you type (/api/idle/settings) and
  /api/settings never overwrites server-owned keys (character.avatar, character.idle, character.idle_file).
- Library: characters/<id>/idle_videos/*.mp4, character.idle_file = the one in use ("" = photo). Older loose
  idle*.mp4 files are moved in once at startup. Settings: dropdown to switch, .mp4 upload (probed with PyAV),
  studio Keep adds to the library; nothing is deleted. Lip-sync prep is cached per video (sha1 of the file) in
  lipsync/<hash>/, so switching back is instant; the old single cache is adopted if it matches.
- Mouth colour: measured on closed-mouth frames, MuseTalk's lower face is ~10 levels darker and ~8 more saturated
  (both decoders, so it is the model, not TAESD). Fix: per-video LAB correction fitted at load (mean/contrast,
  plus a separate lip redness/brightness match). Blended region: brightness -9.7 -> +0.5, saturation +9.3 -> +3.1.
  Costs ~10% speed (39 -> 35 fps). Remaining difference is texture (MuseTalk's lips are soft, 256 px).
- ROOT CAUSE of the 27 s lip chunks: face-alignment sets torch.backends.cudnn.benchmark = True for the whole
  worker (and on every detection). After any face prep in that process, every new batch size (last batch of a
  chunk = 1..8 frames) is re-tuned first: measured 26 s per new size, then fast. The user's session prepped a new
  video at startup -> early replies at 1-4 fps. Fix: benchmark kept off during prep (its setter ignored) and
  forced off before generating. Also made prep's first frame 78 s -> 11 s; a 5 s video now preps in 34 s
  (was ~110 s), 15 s in ~2 min. Verified: prep then talk in the same process, all chunks ~35 fps.
- Alternatives the user found: Livatar-1 (Hedra, not open source) and JoyStreamer-Flash (1.3B, 16 fps on a
  datacenter GPU, no code) aren't usable here; MuseTalk stays.

### v0.10 — mouth look controls per video (2026-10-02)
User (close-up video): wants their own control of brightness / saturation / contrast and of the overlay area
(MuseTalk's blend reaches the cheeks, far from the lips), plus anything else that helps.
- avatar_studio/mouth_look.py: per-video settings in idle_videos/<video>.look.json. Colour: auto match on/off,
  brightness, contrast, saturation, sharpness (unsharp mask). Area: "auto" = MuseTalk's lower-face mask, or a
  custom feathered box around the mouth (X/Y size, X/Y fall-off, X/Y offset, all relative to the face so they
  hold as the head moves; optionally kept inside the face outline). Overlay strength (opacity).
- Grading moved from generation to composing, so cached faces stay raw and new settings apply instantly;
  blend masks rebuilt per frame on change (<1 s).
- Mouth centre tracked per frame from the 20 lip landmarks (stored as mouth.json with the prep; videos
  prepared earlier get a one-off tracking pass, ~18 s for 120 frames). Prep now re-detects the face every
  12 frames so landmarks follow a moving head.
- Settings > Mouth look: live preview from the worker (video | with mouth | blend area + mouth dot), frame
  scrubber, sliders, reset. Preview ~20 ms per update after the first; talking with a custom look ~36 fps.
- Q&A: MuseTalk works per frame (own crop box from that frame's landmarks), so the mouth follows head movement;
  limits are big turns away from the camera, strong tilt, motion blur and things covering the mouth.

### v0.10.1 — Mouth look moved to Lip-sync; no more Edge warning bar (2026-10-02)
- "Mouth look (for the idle video in use)" is now a collapsible in the Lip-sync section (like "Video settings").
- Edge showed "unsupported command-line flag: --use-fake-ui-for-media-stream" (that flag auto-allows every
  site's camera/mic). Replaced by pre-allowing only FriendAlly's own page in its private window profile
  (Default/Preferences, content_settings.exceptions.media_stream_mic) - what clicking "Allow" once stores.
  Tested with a brand-new profile: mic started with no prompt and no warning bar.

### v0.10.2 — oval mouth area, preview fix on close-ups (2026-10-02)
- Custom blend area is now a feathered superellipse: "Corner roundness" 0 = box ... 1 = oval (n = 2/roundness),
  X/Y size and X/Y fall-off still separate (edge found per pixel by bisection, only inside the shape's bounds:
  ~3-6 ms per frame). Default roundness 0.6.
- Bug: Preview frame on a close-up -> "operands could not be broadcast (510,19,3) (510,499,1)". MuseTalk's
  blend box (face box x1.5) runs past the frame edge on close-ups (negative x); the preview's area overlay
  sliced with negative indices. Talking was unaffected (PIL pads). Overlay now clips to the frame.

### v0.10.3 — no extensions in FriendAlly's window (2026-10-02)
- User saw an OrangeMonkey popup ("Please allow user scripts ... chrome://extensions") in the friend's window.
  The private window profile had been signed in with sync on, so the user's extensions (5) synced into it.
  Window now launches with --disable-extensions --disable-sync (standard switches, no warning bar). Nothing
  in FriendAlly needs extensions or extra permissions; only the microphone for its own local page.

### v0.11 — she speaks first; her own world; logs capped (2026-10-02)
User decisions: no latency shortcuts (a human takes time to think; full emotion after everything is said);
no smart end-of-turn; no tools ("a friend, not an agent"); no webcam for now; exit cleanup stays.
- Greeting: when the window reports the mic is listening (once per start, and again after switching friend),
  she speaks first with no filler. Stage direction: she has just come back, the friend opened the window and is
  listening, how long ago the last chat ended, and "where you left off" (1-2 sentences written by the small
  model from the last 16 lines, from her point of view). First meeting: she introduces herself. Setting:
  conversation.greet_on_start (Brain section). Test: "Hey! I'm so glad you're back ..." (5 h gap).
- Her own world: when lines leave the context window, facts she stated about her own life become "self"
  memories (first person: "I live in a small apartment above a bakery"), deduplicated by word overlap.
  Always in context as YOUR OWN LIFE (search hits first, then newest; 8 max) so she stays consistent even when
  no keyword matched. Kept out of the user-memory routing/extraction; sleep tidies them only among themselves,
  first person, never merged with facts about the user. Test: 3/6 lines kept (apartment, cat, old job),
  passing moods/sympathy/questions ignored.
- Logs: trace folder capped at 20 MB, friendally.log at 5 MB; over the cap the oldest 25% goes.
- #5 measured and dropped: Ollama flash attention + q8_0 KV cache saved only ~160 MB (3849->3793 MB chat,
  1734->1632 MB ASR) at the same speed (Ollama 0.34 already does most of it).

### v0.12 — emotion clips, mouth zone for non-human faces, steadier mouth (2026-10-05)
- Emotion clips (user's design): each emotion row can link a video; it plays over the idle video only while
  the user is talking (her live reaction, from the subconscious' partial emotion) and a "sleeping" clip while
  asleep. Thinking and speaking always return to the idle video at once (MuseTalk's mouth is made on the
  idle video only), so clips need no lip prep. Crossfade 150 ms (setting), each expression held >= 3 s while
  listening (setting) so the face doesn't flicker. Two clip layers crossfade; clips are fetched once into RAM
  (blob URLs), only the one on screen is decoded (graphics memory well under 150 MB).
- Settings > Emotions: rows (name, video, upload, remove, + Add), sleeping row, fade/hold, and "Import a
  folder" (one sub-folder per emotion; Idle -> idle video, Sleeping -> sleep clip; optional: add unknown
  folders as emotions). The rows own emotion.available (the main Save can't overwrite them).
- Poppy (stylised creature): face-alignment's 68 landmarks scatter on non-human proportions (her "mouth"
  points landed on an eye) -> landmarks are sanity-checked per frame; if most fail, the crop comes from the
  face detector's box. A mouth zone (left/right/top/bottom sliders as fractions of the detected face box,
  drawn green in the preview) builds MuseTalk's crop so her mouth sits where a human mouth would (measured on
  a real face: mouth width 0.378 of the crop, centre 0.704 down, crop 1.37x taller than wide) -> MuseTalk
  draws Poppy-sized lips at her mouth. Mouth size 0.5-2.5x scales the crop around the mouth.
- Prep in two cached stages: detection per video (detect.json), crop plan per zone/size. Face boxes are
  smoothed over neighbouring frames (centre 5, size 9, wrapping: videos loop). PREP_VERSION 4: every video
  re-prepares once (~2 min per 15 s).
- Decoder test on the 3060 (Poppy, 3 s phrase): fast/24 fps 36.8 fps generated (1.55x real time);
  full/24 14.7 (0.62x); full/15 14.4 (0.98x) - too tight on the 3060, fine on a 4090. Full is slightly cleaner,
  not dramatically sharper (MuseTalk's 256 px is the limit). New setting: mouth frames per second (0/20/15);
  bicubic upscaling of the generated face on close-ups.
- Speech models the user found (both STT): Phonon-2 (English, 164 MB, CC-BY-4.0, streaming, CPU/GPU) and
  Whistle (7 languages, 17 MB, CPU). Either could free qwen3-asr's ~1.7 GB of VRAM; needs an accuracy bake-off.

### v0.12.1 — re-preparing no longer breaks lip-sync (2026-10-05)
User: changing Mouth size a few times broke lips and preview until restart ("keepalive ping timeout").
Cause: each slider release started a 90 s re-prep (4 queued); the worker awaited each load inside its
message loop, so it stopped reading; its queue filled, pings went unanswered and the app dropped the
connection after 20 s; nothing reconnected.
Fixes: the worker's message loop only dispatches (load/prime are tasks); preparation runs without the GPU
lock while the current face keeps talking (build), then swaps in (commit, under the lock); a newer load
stops an older one at its next frame ("superseded"); no keepalive pings on this local connection; the app
reconnects and reloads the friend if the connection ever drops; re-preparing the same video keeps lips and
preview working on the current face. Mouth size and zone now apply with one button ("Apply mouth position
and size"). Stress test (3 size changes 4 s apart, previews every 2 s, 6 spoken turns): two preps replaced,
previews all fine, lips ready again after 80 s, lips kept up while preparing (1.05-1.4x real time).

### v0.12.2 — clearer mouth controls, preview status, console option (2026-10-05)
- Mouth size 0.1-3.0 in steps of 0.1 (crop never under 16 px). Green box = her mouth (where and how wide);
  yellow box = the mouth MuseTalk will draw (green x size), both live in the preview. Finding: MuseTalk lines
  its mouth up with the lips it sees inside the crop (an off-centre box still landed on her lips), so the box
  sets where MuseTalk works and the mouth's scale, not an exact position.
- Status line under the preview: dark red while preparing (with %, "1-3 minutes, the preview still shows the
  old mouth"), when changes aren't applied, or while the image updates; dark green "Preview up to date".
- Console: "lip-sync preparation running: <video>" / "complete in m:ss".
- Mouth look split into folding sections: preview / position and size / colour / blend area.
- App > "Hide the console window": shows during start-up, hides once the window connects; unticking shows it
  at once. With it hidden, closing FriendAlly's window closes FriendAlly (8 s grace for reloads; the Settings
  page keeps a /ws/presence connection so switching pages doesn't count). Starting FriendAlly again shows a
  hidden console. start.bat now pauses only on errors (a normal close closes the CMD too).

### v0.12.3 — quieter console, crash recorder, safer video probing (2026-10-05)
- User saw "can't reach this page" after Save -> Back. Logs: the app stopped between 15:31:52 and 15:36:38
  with no error, no shutdown line and no Windows crash record; hide-console auto-close was off (not the
  cause). Not reproduced. Added: faulthandler -> runtime/crash.log (native crashes), uncaught errors and
  thread errors -> friendally.log, an exit line, a "server shutting down" line, and a dated "starting" line
  per session (the log only had times, so days ran together).
- Likely suspect fixed: Settings probed every library video with PyAV (30 for Poppy) in parallel threads
  (FFmpeg/PyAV isn't reliably thread-safe). Probing is now one at a time and cached per file (0 ms again).
- Console noise removed: asyncio ConnectionResetError on browser disconnects (custom loop exception handler),
  MuseTalk sd-vae .bin converted once to safetensors (no "no file named ... safetensors" / "unsafe
  serialization"), weight_norm / LSTM dropout / HF "unauthenticated requests" / local_dir_use_symlinks
  warnings, worker progress bars.

### v1.0 (tag) — 2026-10-05
Everything above, tested by the user end to end: talking friends with memory (own world too), greeting,
emotions + emotion clips while the user talks, idle video library, MuseTalk lip-sync with mouth look controls
(zone/size for non-human faces), quiet console, crash recorder.

### v1.1 — share friends (2026-10-05)
- Export (Settings > Friends > Export): one zip (friendally_friend.json manifest, character.yaml,
  identity.md, avatar, idle_videos/*.mp4 + *.look.json). Asks about memories: "without" is the default;
  "include" shows a privacy warning first. memory.sqlite is copied with SQLite's backup API (safe while she
  is talking). Lip-sync caches are left out (rebuilt on the new computer). Poppy: 63 MB in 0.6 s.
- Import: upload -> inspect -> if the file has memories, ask "start fresh" (default) or "import with their
  memories". Never overwrites: a second Poppy becomes "Poppy 2". Zip entries are whitelisted (no paths outside
  the friend's folder). Emotion links, sleeping clip, idle video and mouth zone all carry over.
- Remove: off the list, folder moved to removed_friends/<id>_<time> (not deleted); the active friend can't be
  removed. Version shown in Settings.
- Starter friend: a fresh install (no friends yet) imports starter/*.zip without memories. Poppy will be the
  starter (the user's tuned Poppy, exported without memories).

### Speech-to-text bake-off (2026-10-05)
Test set (tests/stt_testset.py): 24 LibriSpeech read-speech clips + 12 conversational lines (Kokoro voices,
light noise), 248 s. Runner: tests/stt_bakeoff.py in a separate .venv-stt-test (the app untouched).
| engine | real WER | chat WER | per clip (median) | memory |
| qwen3-asr 0.6b (Ollama, GPU) | 3.4% | 0.8% (only "favourite"->"favorite") | 160 / 121 ms | GPU 1.76 GB |
| Whistle (cactus-needle, CPU) | 8.3% | 5.6% ("beagle"->"beetle", "pasta"->"posted") | 714 / 177 ms | RAM 76 MB |
| Phonon-2 (fermion, CPU) | not run: the 163 MB model downloads at ~3-100 KB/s from HF's US CDN |
Whistle sends anonymous usage counts unless NEEDLE_TELEMETRY=0 (no audio/text). Verdict so far: qwen3-asr
stays; Whistle is too error-prone for a friend who has to understand you.

### v1.2 — emotion strengths, imports folder, GPU tiers, Phonon-2 tested (2026-10-05)
- Emotion rows have a strength: "All strengths" (default) or one of the intensities; a strength row overrides
  "All" for that strength (sad/All=Sad, sad/strongly=Crying; angry/slightly=Annoyed, angry/All=Angry,
  angry/intensely=Rage). Stored as "angry" / "intensely angry"; the window already looks up the exact one first.
- imports/ folder: drop shared friend zips in; Settings > Friends lists them (name, videos, size, "includes
  memories"), Import asks about memories when the file has them; "Open the imports folder" button.
- tools/gpu_tier.py + setup.bat: >= 16 GB high (Qwen3-TTS voice, full lips; downloads the Qwen model),
  10-15 GB standard (Kokoro, fast lips), less / no NVIDIA basic (Kokoro, no lips). Tested at 24/16/12/8 GB.
- Phonon-2 (CPU, model downloaded by the user, checksum OK): real 3.6% / chat 0.0% WER - as accurate as
  qwen3-asr (3.4% / 0.8%) with no GPU memory (1.4 GB RAM), ~0.3 s slower per utterance (410-540 ms vs 120-160).
  A "Poppy" hotword changed nothing. Candidate "Hearing" option to free 1.76 GB of VRAM.

### v1.3 — friend housekeeping, Hearing choices, clearer lip-sync status (2026-10-06)
- Emotion strengths: three (slightly / moderately / intensely). Old "strongly" settings and links become
  "intensely" automatically (startup, and when importing older friend files).
- Removed friends are kept as removed_friends/<Name>.zip (memories and "Start fresh" archives included); they
  show in the import list (source "Removed friend"). Removing the same friend again replaces that zip.
  All or nothing: zip, check it, move the folder out in one step (retries while e.g. the lips still read a
  video), then delete; a cut-short removal is cleaned up at startup. Old removed folders are zipped at startup.
- Any friend can be removed, including the one you're talking to (switches to another, or to none).
  Zero friends is a normal state: the main window says so, Settings shows only Friends + App and a welcome
  (add the starter friend / import / create / read the guide). Fresh installs no longer auto-create a friend
  (old runtime/ data is still migrated once). New README + in-app guide (/readme).
- Videos keep their own file names on import; Settings > Character > "Your videos" lists each with what it's
  used for (idle / emotions / sleeping) and Rename (updates every link; lip prep is reused).
- Lip-sync status always visible next to Save (dark red preparing % / starting, dark green ready, grey off).
  Apply buttons on Voice, Brain, Hearing, Lip-sync. Full-quality lips warn on cards under 16 GB.
- Hearing: Phonon-2 (CPU) added (models/phonon-2; fermion-research + zstandard in the app env, nothing else
  changed). Info tip + description per option. The ASR model list shows every ASR model in Ollama (the
  user's 1.7b appeared). Spoken test through Phonon: 6/6 heard right, 0.5-0.8 s per final transcript.

### v1.4 — starter friend talks at once, welcome + Help, "None" options (2026-10-06)
- Neutral wording in Settings, the guide and logs ("your friend", "they"); the example voice description stays.
- No friends at start-up: the starter friend (starter/*.zip or a plain friend folder; a folder's lip-sync
  prep is reused, its data/ memories never) is added and loaded, so a new user is talked to at once. Only
  without any starter does the "no friend yet" mode appear.
- Welcome window: the first time Settings opens (app.welcome_seen), and any time via Help next to Friends.
- Remove works on the friend you're talking to (the button was still disabled in the page).
- /avatar with no friend crashed (TypeError on Path / None): falls back to the placeholder.
- "None" options: Voice engine None (replies as captions, no thinking sounds, memory/notes as usual),
  Hearing None (microphone ignored, "type to talk"), Lip-sync Quality None (replaces the on/off tick box).
  Switching hearing away from an Ollama ASR model unloads it from Ollama. Test with all three None: captions,
  no audio; GPU = brain 3.8 GB + app 156 MB.

### v1.5 — one name per video, Prompts section, emotions without strengths (2026-10-07)
- Welcome kept coming back: the main Save wrote the page's (stale) copy of shared settings over config.yaml.
  Settings owned elsewhere (app.welcome_seen, hide_console, setup, active_character, prompts) are now always
  kept from the server's copy (GLOBAL_OWNED).
- Labels: "Update lip-sync" next to "Default blend settings"; "Apply lip-sync model".
- Videos: a slot shows the file's own name. /api/idle/import_one takes the slot(s) and a mode: same content =
  reused; same name and only this slot (or nothing) uses it = replaced (new spelling taken, links follow);
  same name used elsewhere = "Double-up detected" → rename to Name(1).mp4 / replace everywhere / skip (folder
  import also has "rename every double-up"). Folder import works flat (Videos\Poppy\Angry.mp4 → every emotion
  whose words include "angry"; Idle / Sleeping; a picture → offered as the photo) or with sub-folders;
  unmatched videos are skipped unless "add as new emotions" is ticked. "Remove unused videos" button.
  Export/remove zips only hold used videos (Poppy: 159 MB instead of ~560 MB). Tested on a copy: all pass;
  removing unused freed 425 MB.
- Emotions may have no strength list (phrases like "angry or hateful" on their own): the JSON schema left an
  empty enum (Ollama 400); intensity is now left out of the schema and the prompt.
- Prompts: every prompt moved to core/prompts.py as templates with {placeholders}; Settings → Prompts shows
  and edits them (shared; only changed ones stored under `prompts:`), with Default per prompt and "What was
  sent last" (the exact messages and answer of each kind, kept in memory). Checked old vs new output for all
  22 prompts with a fake model: identical.
- Learning: "she keeps mentioning where she lives" comes from the identity (Poppy's is mostly about her tree
  house and forest; everything in Identity is in every reply prompt), not from YOUR OWN LIFE (empty in test).

### v1.6 — friend settings travel with the friend, folder import makes emotions (2026-10-07)
- The user's prompt edits are now the defaults (rules: "respond like a normal human", short replies with
  examples, fewer questions, OK to say "I don't know"; softer YOUR OWN LIFE / memories headings; greetings as
  plain stage directions). Two typos fixed. Their config.yaml copy was removed (backup:
  runtime/backups/config_before_v1.6.yaml). Checked recall with these prompts: listed memories answered
  correctly (sister, coffee place, dog), an unlisted one ("sister's job") got "I don't actually remember".
- Friend-level settings moved into the friend (CHAR_KEYS): prompts, llm.temperature, conversation max
  sentences / reply tokens / recent turns / greet / notes / sleep-after, sleep tidy hours and batch. Settings
  > Prompts saves to the friend; the main Save keeps them (server-owned). Export (and Remove's zip) writes
  every friend-level setting into character.yaml, including ones still equal to this computer's values; import
  drops prompts that equal this version's defaults so they keep getting improvements. Machine settings
  (models, hearing, voice engine, lip-sync, app) are never exported. Round trip tested: 14/14 checks pass.
- Folder import: a video with no matching emotion always becomes a new emotion named after the file (the
  "also add" tick box is gone); a video whose name is already linked (any strength) replaces it. Tested with
  Poppy reduced to 6 emotions: all 28 videos linked, 20 new emotions, idle and sleeping set.
- "Remove unused videos" moved next to "+ Add emotion" (it was hidden inside "Your videos"); it saves the
  emotion list first, then deletes videos nothing uses, plus mouth-settings files of videos that are gone.

### v1.7 — release clean-up and one installer (2026-10-07)
- Starter Poppy (starter/poppy, a plain folder, 156 MB): her 28 linked videos, mouth settings, the prepared
  lips for her idle video's current mouth settings (so a new user doesn't wait), no memories. "neutral" added
  as her resting mood (her list had none and the default was "pouting"). Starter folders can be imported
  from Settings (welcome window / imports list) as well as zips.
- Private and dev-only data moved (not deleted) to C:\FriendAlly_private_backup: the live Poppy with memories,
  runtime (logs, traces, window profile), runtime_test, tts_bakeoff, cache, Videos, the old Mog character
  folder, personal notes, the dev venvs, the old config. The user also has both Poppy exports in Downloads.
- config.yaml back to clean defaults (no active friend, welcome not seen, console shown, Kokoro, fast lips,
  Qwen3-ASR hearing); setup chooses the rest for the graphics card.
- setup.bat: installs uv and Ollama if missing; Python 3.12 inside the folder (.python, never the registry,
  never another install's Python); both environments with exact tested versions (requirements.txt,
  requirements-video.txt, torch 2.11.0 cu128); then tools/setup_models.py: Ollama models, Kokoro, Phonon-2
  (optional), MuseTalk code (pinned commit zip, no git needed) + weights + landmark models (not on basic),
  Qwen3-TTS (high only), and the quality settings for the card, adjusted to what actually downloaded.
  Safe to re-run; start.bat runs it until runtime/setup_done.txt exists.
- Docs moved to docs/ (plan, spec); obsolete download scripts removed (the idle-video model download stays:
  download_idle_video_models.bat). .gitignore keeps friends, memories, logs and installs out of git;
  .gitattributes keeps .bat files CRLF.
- Fresh-install test (git archive of the release, unzipped to C:\FriendAlly_fresh, RTX 3060): setup.bat ran
  through (standard tier; Kokoro's 56 files downloaded; MuseTalk code from the pinned GitHub zip; MuseTalk
  weights and Phonon-2 pre-copied because this connection ran at ~21 KB/s that night). Starter Poppy moved in
  by herself, all models ready in 30 s, her shipped lip prep reused (lips ready in 6 s instead of 1-3 min),
  three typed turns: voice + lip frames + emotions (happy / worried / sad), first audio ~1.9 s. Welcome shown
  on the first Settings visit only.
- Found by that test: `ollama pull` on a model that's already there downloads a newer version if one exists
  (qwen3.5:4b had a new 675 MB layer upstream). Setup now pulls only models that are missing. uv also picked up
  another install's Python through the Windows registry: setup now uses --managed-python and doesn't register
  its Python. Hugging Face symlink / token warnings silenced in setup.

### v1.8 — Phonon-2 by default, steadier Qwen voice, leaner Full lips, lip-sync Advanced, memory recall rebuilt (2026-10-10)
User report from the RTX 4090: Phonon-2 never installed (setup didn't fix it); Qwen voice drifts between a cute girl
and a 30-year-old woman; Full lips + Qwen3-ASR went over 24 GB (had to drop to 15 fps); asked what Fast/Full are,
for an Advanced lip-sync section, control over memory recall (prompts, models, embeddings), 150 reply tokens,
Poppy's blend 0.60 x 0.13, 50 ms crossfade, console hidden by default.
- Phonon-2: the Hugging Face repo ships phonon-2.bps.tar.zst; setup downloaded it but never unpacked it.
  core/phonon_install.py downloads, checks SHA256SUMS, unpacks (zstandard + tarfile) into models/phonon-2;
  tested: byte-identical to the manual install. Used by setup and by a new "Download Phonon-2" button under
  Hearing. Phonon-2 is now the default hearing on every tier; if it's missing at start-up, Qwen3-ASR hears.
- Full lips memory: measured on the 3060 (tests/lip_vram.py): Full kept 8.8 GB reserved, of which PyTorch
  only ever used 2.9 GB: loading/preparing needs a lot briefly and the caching allocator kept it. The worker
  now releases it after warm-up and after preparing a face: Full 8.8 -> 4.6 GB (batch 4: 3.6 GB), Fast 3.1 ->
  2.6 GB, no speed change. That was the 4090's 24 GB overflow.
- Tiers re-based on measured use (brain 3.8, Qwen voice ~4.6, lips 2.6 / 4.6, Phonon 0 GB): best >= 20 GB
  (Qwen + Full), high 16-19 GB (Qwen + Fast), standard 10-15 GB (Kokoro + Fast), basic. No more "Full on a 3060".
- Fast/Full = which decoder (TAESD vs the SD VAE), not a set of floats. Lip-sync > Advanced exposes the real
  knobs: frames per batch, audio context (MuseTalk padding), face position/size smoothing (part of the prep
  cache key), enlarging filter, JPEG quality. Changing them restarts the worker (tested: --batch 4, --options).
- Qwen voice drift: VoiceDesign re-creates the voice from the instruction every sentence, and the emotion
  directions described a different voice ("heavy, tearful voice", "shouting"). Directions now describe delivery
  only, prefixed "Exactly the same voice in every line"; emotion phrases are looked up word by word; sampling
  temperature 0.7 (new "Voice steadiness", per friend) and a fixed seed per line. New concrete default voice:
  "A cute 14-year-old girl with a high, light, sweet voice ...". A pitch-based consistency metric
  (tests/voice_consistency.py) proved useless (emotion moves pitch more than identity), so judged by ear.
  The real fix (design once, clone with the Base model) is left to the user's decision.
- Config split: config.default.yaml (tracked) + config.yaml (the user's, ignored, made on first start; new
  default keys merge in). The user's local config had picked up personal state again.
- Memory recall rebuilt (core/subconscious.py, core/memory.py):
  * optional embeddings: an Ollama embedding model (default nomic-embed-text, on the processor via num_gpu 0,
    ~40 ms a query); vectors stored per memory with the model name, cleared on rewrite, re-embedded in the
    background on friend load / model change; the app downloads a missing embedding model by itself (tested
    with all-minilm: pulled, 5 memories re-embedded).
  * optional "Smart memory search": new prompt "search" (topic, categories, keywords, asks_to_remember from
    the last N turns), sent together with the emotion prompt in ONE call when both use the same model
    (two parallel calls share the GPU: 0.7 + 1.7 s vs ~1.0-1.6 s together); the final pass reuses it when it
    was worked out on >= 60% of the final words.
  * scoring prompt now gets the topic and knows "you / over there" is the friend's own world; a memory that
    contradicts what the user says counts as relevant (hates horror films vs. "watch something scary").
  * Settings: Memory > How memories are found (smart, turns, categories, keywords, user words, by-meaning count,
    minimum similarity, search everywhere); Brain > memory model, embedding model, processor / graphics card.
  * Spoken test, 4 memories asked about in other words + 2 small-talk lines (tests/e2e.py say, tests/recall_test.py):
    words only (old way): 1/4 found, 2.0-2.6 s to first audio; smart search: 3/4, 2.8-4.2 s; embeddings + smart
    off: 4/4 and nothing on small talk, 2.4-2.8 s. Default: embeddings on, smart off. qwen3.5:0.8b as the memory
    model: 2/6, rejected. Recall threshold default 0.3 -> 0.5 (0.3 let a 0.30 coffee memory into a weather question).
- Defaults: max reply tokens 150, emotion crossfade 50 ms, console hidden; Poppy's blend 0.60 x 0.13.


### v1.8.1 — lip-sync settings wait for "Apply lip-sync model"; short voice description (2026-10-10)
- Quality, frame rate and Lip-sync > Advanced are only sent by "Apply lip-sync model": Save and the other Apply
  buttons keep what's running (so trying settings never restarts the lips). "Not applied yet" + "Back to
  what's running" while the form differs. Tested: Save and Apply voice kept batch 8 / audio 2; Apply lip-sync
  model restarted the worker once with batch 4 (2 worker starts in total).
- Voice description default "A cute 14-year-old girl." (user: few words that fit only one voice; long
  descriptions let each sentence pick a different voice). Voice cloning dropped: graphics memory goes to
  lips and the brain instead.

### v1.8.2 — one "Update lip-sync" button for the whole Lip-sync section (2026-10-10)
User (with a mock-up): two buttons ("Apply lip-sync model", "Update lip-sync") did overlapping things; pressing
both left "Preview up to date" + "No preview" and progress stuck at 0%. Wanted one button at the bottom, the
mouth look sections inside the preview, an Automatic tick box, three Default buttons, American "color".
- Cause: each button started its own job (a worker restart and a re-preparation); the restart killed the
  preparation, the page only followed one of them, a preview was asked of a worker that was down, and
  LipSyncClient.stop() left the old "preparing" % behind (a failed restart would show it forever).
- POST /api/lips/update: the model settings, timing and this video's mouth look in one request; exactly one
  of restart (model settings changed; the load prepares with the new look) / re-prepare (position or size
  changed) / new color or blend. /api/lips/look reports updating + stage + error; stop() clears preparing.
- Settings: Advanced, then "Mouth look preview" containing Mouth position and size (Automatic tick box,
  sliders greyed while ticked), Mouth color, Mouth blend area, each with its Default button; one "Update
  lip-sync" + "Back to what's running" + "Not applied yet". Every change is a draft shown in the preview; the
  page follows the update (restarting / preparing N%) and refreshes the preview when the lips are ready.
- Default lip timing -300 ms everywhere. Tested on the 3060 with Full + batch 16 + audio 4 + JPEG 95: color only
  (applied in ~3 s, no restart), Default position (Automatic: re-prepared 1:36, preview refreshed), batch 8->16 +
  blend (restart, ready 9 s after the models loaded, preview refreshed), Back to what's running.

### v1.9 — imagined-memory recall, embeddinggemma, emotion on memories, lip-sync fixes, watchdog (2026-10-11)
User asks (after the 4090 test): Default advanced settings button; "sound around each mouth frame" 3-4 drops lips;
smoothing 20 lines the mouth up best; Default position should restore Poppy's values and leave Automatic alone;
a way to add embedding models (embeddinggemma-2) and run them on CPU or GPU; after Windows sleep "Starting
lip-sync..." never ends; a memory benchmark (500-10,000 memories) to see what's viable in ~5 s; emotion and
categories in each memory; recall by an IMAGINED memory, and imagination when nothing is remembered.
- Sound around each mouth frame: tests/lip_context.py: every setting makes every frame for every sentence (incl.
  Qwen-sized 0.7 s pieces), but MuseTalk was trained with 2: mouth movement measured 18-30% less at 3, 25-35%
  less at 4 (barely moving in quiet parts) - that was the "no lip-sync". Option removed (fixed at 2).
- Lip-sync defaults from the user's 3060 settings (tests/lip_settings_check.py, RTX 3060, Fast): batch 16 = 68
  mouth frames/s (batch 8: 57), 3.5 GB while talking; smoothing 20/20; Lanczos; JPEG 95 (100 = 242 KB frames,
  4x the size for no visible gain). Smoothing is now always in the prep cache name (PREP_VERSION 5).
  "Default advanced settings" button. Poppy's mouth = the user's values, also saved as Idle.look.default.json:
  every "Default ..." button goes back to the video's own defaults; Default position no longer touches
  Automatic. Starter Poppy ships prepared lips for them (ready in 4 s).
- Watchdog: restarts the lip-sync when its worker exits (at once), when it hasn't been ready for 2 minutes, or
  when the computer wakes from sleep (a >30 s gap in a 5 s loop). Tested: killed worker -> restarted; app frozen
  40 s -> restarted, ready 24 s later.
- Memory benchmark (tests/memory_bench.py, outside the app: realistic made-up memories + 30 planted ones asked
  about in other words): searching is never the problem - 10,000 memories: ~4 ms by meaning, 0.5 ms by words,
  query embedding ~46 ms (CPU). Accuracy is: top-10 hits of 30 at 10,000 memories: words 3, what was said 11,
  bold imagined memory 7, PLAIN imagined memory 15 (embeddinggemma:300m). Models (plain, 500/2,000/10,000):
  embeddinggemma:300m 20/17/15, qwen3-embedding:0.6b 23/19/15 (3x slower on CPU), nomic-embed-text 21/14/10.
  With tags in the memory text and embeddinggemma's task prompts: 21/30 at 2,000, 18/30 at 10,000. Similarity:
  real matches ~0.47, small talk <=0.36 -> min similarity 0.35. embeddinggemma-2 needs Ollama's MLX (Mac only).
  Ollama updated here to 0.40.2.
- Recall rebuilt around the imagined memory (HyDE): the search prompt writes a plain imagined memory + a neutral
  subject + keywords + asks_to_remember (with the emotion, one call, on the FINAL words only - running it on
  every partial transcript queued ~2 s calls in Ollama and once delayed a reply 6.7 s); by-meaning search with
  the imagined memory, words search over everything (categories no longer needed); the scorer sees the neutral
  subject (the imagined sentence misled it: "favourite horror movie" vs "hates horror movies", "coffee shop near
  the park" vs "Rosie's near the train station"). Whole pipeline on the benchmark files (tests/recall_scale.py):
  14-16/30 reach the conversation at 2,000 and 10,000 (imagining off: 4-6/30), ~2.3-2.4 s per pass. Live spoken
  test: 8/8 right (5 memories recalled, nothing on small talk), end of speech -> first audio 3.4-4.6 s.
- Guessing: when nothing is remembered and the user asks about the past, a plausible guess ("Is it Maya?", "Was it
  Bali?") is given to the reply as a guess (prompt "guess", setting never / when asked / always). A "bold"
  imagination prompt was rejected: it invented things like a dead sister.
- Memories now store emotion + a second category (memory maker prompt); the embedded text is "memory | Category:
  a, b | Emotion: e | Keywords: ...". New memories are embedded right after they're made; the embedding model
  is downloaded if missing and warmed at start-up.
- Settings > Memory: embedding model, processor / graphics card, memory model, and "Get another model" (any
  Ollama model by name, with progress) moved here from Brain.

### v1.9.1 — a friend's arrival look is its default; Poppy's look is FriendAlly's default (2026-10-11)
- User: Poppy's mouth settings work best (likely also on realistic faces of a similar size), so they are the
  built-in default for new videos / new friends (mouth_look.DEFAULT_LOOK, incl. her mouth zone; the zone sliders
  start there too). An imported friend's look as it arrives becomes each video's *.look.default.json (also for
  older friend files that have none), so "Default ..." returns to how that friend came, without re-importing.
  Defaults travel with Export. Tested: older-style "barbarian" zip -> defaults file made from its own look,
  re-export includes it, starter keeps Poppy's.
- Guessing stays "when asked to remember" by default (the human-like one); imagining what to look for is on.


### v2.0 — Prompt Builder, memories about anyone, About you, import by parts (2026-10-12)
Design agreed in docs/Prompt_Builder_Plan.md.
- **Prompt Builder** (core/pipeline.py, Settings > Prompts): every prompt is a step made of entries (text,
  stored entries, live information, 🔒 split / answer format / Reply context), with sub-entries before and after a
  main entry that disappear with it (or an "if empty" text), on/off, move, remove, "+ Add entry" (only what the
  step has), per-entry options (lines, max, part, "you" for the friend's name, only-if-asked, guess label, show,
  no blank line before). Preview (with "pretend" ticks per live entry, last real values or sample), What was sent
  last, Test this step (nothing saved), usual speed, Default per step, Save / Restore default prompts. Answer
  formats (JSON schemas) live in pipeline.answer_schema, shared by the app and Test. core/prompts.py is gone.
- Per friend: prompts.json (current) and prompts.default.json (what they arrived with). Old edited templates in
  character.yaml move over once at load (Rules, time, just-met, greetings; the YOUR OWN LIFE ending is updated;
  anything else falls back to the new defaults and is logged).
- **Turn path**: live emotion -> (final) emotion + Imagine in one call (about + guess + subject + keywords +
  asks_to_remember) -> search by meaning ("about") and words -> Judge -> Reply. The judge scores real memories
  first and the guess **on its own** only if none pass: scored side by side, the 4B model treated them as rivals
  and gave the real memory 0.0 ("Ann" lost to the guess "Maya"). The guess goes in labelled as imagined ("say it
  as a guess or a question, never as a fact"; 4/4 hedged in a direct test).
- **Layout matters**: the Judge laid out with a blank line between each line scored every right memory 0.0
  (3/3 runs); the old tight layout 1.0. Entries got "tight" (no blank line before); defaults keep the old layout
  where measured (Judge, emotion strengths). Imagine no longer repeats the mood (it's in the same request).
- **Memories about anyone** (memory.about = user / friend / someone), third person with names; the old "self"
  facts and the separate own-life step are gone. The first sleep after updating rewrites a friend's first-person
  facts in the third person (tested: "I live in a little treehouse by the creek." -> "Poppy lives in a little
  treehouse by the creek."; needed a first_person/third_person answer, the plain ask returned them unchanged)
  and writes About you from the user memories.
- **About you** (data/about_you.md, Settings > Memory, "Let … update this"): written by the About you step when
  lines leave the conversation; updated when the model says changed or adds 3+ new words (it said changed=false
  while adding a son). Goes with Memories (export, import, Start fresh).
- **Import by parts** (Identity / Prompts / Videos / Memories) into a new or an existing friend: backup first
  (backups\<Name> <date time>.zip, listed for import), warning written for what's ticked, "Also change …'s name"
  (folder renamed at the next start), Prompts add missing emotions, Videos take over same-named emotions and
  same-named files, Memories replace. Imported prompts become the defaults. The loaded friend is unloaded during
  the import and reloaded after. Tested on a copy: all of it, plus a new friend from Videos only.
- Measured on the 3060 (test copy, lips off): Preview/Test of every step 0.5-1.5 s; spoken turns end of speech to
  first audio 3.7-4.6 s; recall_offline (2,000 memories) 6/8 at ~2.5-3 s per pass (the two "misses": the file
  really has cousins; a 0.5 "related" cooking memory).
- Memories step checked with tests/window_memory_prompt.py (8 cases, 2 runs: 8/8). Learned: an example name in
  the prompt leaks ("Mia, the user's sister" turned Emma into Mia), so the examples have no names; the friend's
  own small talk got saved until "greetings, how anyone feels right now" were excluded; "about" is corrected in
  code when the fact starts with the friend's name.

### v2.0.1 — the user's prompt edits as defaults, saved versions, Save fix (2026-10-13)
- Bug: Settings' main Save failed ("Cannot read properties of undefined (reading 'includes')"): the Prompt
  Builder's Preview ticks used data-k, the attribute of real settings fields, so the tick named "emotion" replaced
  the emotion settings in what was sent. Ticks use data-live now, and Save only reads fields outside Prompts.
  Nothing was damaged (it failed before sending).
- The user's edits are FriendAlly's defaults now (new friends and starter Poppy): Rules; Live emotion without
  named emotions ("positive emotions when positive things are said..."); About you under 100 words (cut at 120);
  the Judge's note. Their Imagine (vaguer examples: "The user has a family member.") was copied word for word by
  the model, so search looked for any relative: recall_offline 5/8 vs 6/8. Kept their aim (no invented details)
  with "exactly as specific as what was said" and examples on subjects nobody asks about (the old "Maya" example
  was every sister's name): 7/8, three runs (the miss: the file really has cousins). The emotion wording picks as
  well as before (10 lines; "I stepped in gum again" now annoyed instead of neutral).
- Their Poppy: their exact version is in slot 1 ("My edits (13 Oct)"); Poppy uses the new defaults.
- **Saved versions** (Settings > Prompts): 9 named slots per friend (<friend>/prompt_saves/slotN.json) + Default
  (load only). Save into a slot also puts that version in use; Load asks first if the edits on screen aren't saved
  or the version in use isn't in any slot. Replaces "Restore default prompts".
- Save prompts checks every step (put together with sample information, as Preview does): a step that can't work
  (e.g. nothing below the 🔒 line) is named, marked red and opened; nothing is saved.

### v2.1 — daydreaming, lip-sync saved versions, reasoning models, fixes (2026-10-17)
- **Sleeping video missing (sometimes)**: a race in the main window. Started up, she is usually asleep already
  (models load ~50 s, sleep after 60 s); if "SLEEPING" arrived before the idle video had loaded, the sleeping clip
  was skipped and never tried again. The idle video's load now re-checks the clip.
- **No greeting on the 4090**: it had no microphone, and the greeting waits for "the microphone is listening".
  With no microphone at all she now greets anyway (you can type). Earlier hellos are left out of what the
  Greeting and Where we left off see: shown them, she repeated the last greeting word for word (3 starts in a row,
  "...after those three days"), and the time since the last chat now counts from real conversation.
- **Lip-sync**: after choosing another idle video the preview said "up to date" with no picture (its lips were
  still being prepared): it now says so and shows the preview when ready. A new idle video starts with the mouth
  look in use (or the friend's latest), not FriendAlly's default. **Saved versions**: 9 named slots per friend
  (lip_saves/) with the mouth look + Advanced; Load fills the section, Update lip-sync applies it (as everywhere
  in that section); Default = this video as it arrived + Advanced as shipped.
- **Prompts** (tested with tests on the real model): Rules gained "don't repeat yourself" (tell me a joke x4: 4
  different jokes; before, she gave up after 2) with short everyday replies allowed (8x "want another?": natural).
  Asking about the user: a line in the Rules was never followed (first meeting, 6 lines: no name asked); a
  reminder next to what the user said, only while About you is empty, works (asked their name; told "I'm Steve",
  used it and stopped asking). About you is now updated after every reply while it has under 25 words (else only
  when lines leave the conversation, 40 lines later). Notes / Where we left off use the user's name and pronouns
  from About you, "they" only until known; About you starts with name, gender, age. New friends' identity
  template is "You are {name}...". Where we left off says so when nothing in particular was going on.
- **Daydreaming** (Settings > Brain; Prompts > Daydreaming: Daydream, Worth asking?, Ask it): on each tick of the
  sleep timer, a chance (default 0.1); two random words (core/daydream_words.txt, our own list) + two random
  memories -> three ideas -> one question; Worth asking? scores sense and interest 0-10, both must reach the bar
  (default 6) and it mustn't have been talked about. Then she asks it out loud (waking if asleep), else she sleeps
  / sleeps on. Only while the main window is visible and its microphone listens; never saved for later. Tuning:
  yes/no checks rejected everything (makes_sense always false); plain 0-10 scores passed nonsense (10/10 at 8-9);
  simple-question examples + "be strict" anchors: 5/12 passed and they were the sensible ones.
- **Other conversation models** (the user's 4090: text on screen and moving lips but no voice, ~10 s hangs, with
  a DeepSeek-R1 "uncensored" and a Qwen 3.5 9B abliterated): DeepSeek-R1 ignores think=false and reasons before
  every answer; the reasoning used the whole reply budget (150 tokens) and the reply came back empty after 3-7 s.
  Each model is now tested once (runtime/models_thinking.json); models that always think get 1024 extra tokens
  (also for JSON steps) and Settings warns (DeepSeek-R1 8B on the 3060: replies 4-7 s later). Reasoning written
  into the reply (<think>...</think>, or a stray </think>) is removed before speaking; "sentences" without a letter
  are skipped; Qwen3-TTS stops a sentence at about twice the time it could take (it can run on in near-silence on
  text it can't read: moving lips, no voice).
- The 4090 logs confirmed it: "MIC: ERROR NotFoundError: Requested device not found" at every start, then no
  greeting. The sleeping clip that didn't show was on a friend whose idle video has a sound track (a bigger file:
  it loaded after "asleep" arrived, the race above); sound formats themselves are fine (AAC, MP3, Opus and PCM
  sound tracks all play muted in Chromium; tested).
- **Emotion videos' sound** (Emotions): optional, with a volume; only while the user talks (the clips only show
  then), fading with the crossfade; muted if the browser doesn't allow sound yet. Echo cancellation is on for the
  microphone (the same that lets you interrupt her).
- **Other models, tested on the 3060** (Reply step, Poppy, 3 lines; time to first word once loaded):
  qwen3.5:4b answers at once; huihui_ai/qwen3.5-abliterated:9b answers at once (~0.4 s), clean text;
  llama3.2:3b answers at once (~0.3 s), clean text; gemma3:4b answers at once (~0.4 s), clean text;
  deepseek-r1:8b and huihui_ai/deepseek-r1-abliterated:8b always think (4-15 s), now with room to think and a
  Settings warning.
- "Lips moving, text on screen, no voice" (4090, once): couldn't be reproduced, also not by the user. The lips are
  made from her voice audio, so the voice was made and reached the window but wasn't heard: most likely the
  sound output on that computer (it also had no microphone). The window now writes its sound output state to the
  trace each time she starts talking, an AUDIO-STALLED line if the browser's audio clock isn't moving, and a line
  when a sound device is added or removed.

### Voice bake-off (2026-10-17, for a consistent voice; tests/voice_bakeoff.py + voice_bakeoff_page.py)
Same 8 lines, 7 ways, RTX 3060 with nothing else loaded. Consistency = the 1.7B Base speaker encoder's fingerprint
of each line vs the designed reference clip (may favour clones slightly: it's the cloning model's own encoder).
| method | like the reference (lowest line) | first audio | speed |
|---|---|---|---|
| voice design, temp 0.7 (now) | 97.9% (96.7%) | 0.44 s | 0.56x |
| voice design, temp 0.9 | 97.8% (97.1%) | 0.43 s | 0.55x |
| clone 1.7B Base (ICL, 0.9 settings) | 98.9% (98.6%) | 0.49 s | 0.61x |
| clone + emotion instruction | 98.8% (98.5%) | 0.49 s | 0.62x |
| clone, a reference per emotion | 98.2% (97.3%) | 0.49 s | 0.62x |
| clone, fingerprint only (x-vector) | 98.7% (98.4%) | 0.43 s | 0.55x |
| clone 0.6B Base | 98.8% (98.4%) | 0.47 s | 0.76x |
Cloning halves the drift (worst line 1.4% off vs 3.3%) for ~50 ms more before the first sound. Emotion has to be
judged by ear (listening page published for the user).

### v2.2 — cloned voice, saving on close, fixes from the 4090 tests of 2.1 (2026-10-18)
- **Voice engines** (Settings > Voice): Qwen3-TTS cloned + emotion (1.7B Base, ~5.1 GB on the 3060), cloned small
  (0.6B Base, ~3.3 GB), designed every sentence (1.7B VoiceDesign, ~4.6 GB, as before), Kokoro, none. Chosen from
  the bake-off: the user liked "clone + emotion" best (steadiest by fingerprint, 98.8% / worst line 98.5% vs
  96.7% today, +50 ms to the first sound). Each friend's voice is voice/reference.wav + .json (what is said, how
  it was made); a friend without one gets it made once from their description (or starter Poppy's clip when the
  description is hers). Make 3 takes (the design model is loaded for a moment: 29 s on the 3060 with the clone
  loaded), Use this one, or Advanced: upload a recording (decoded with PyAV, trimmed to 20 s, written down by the
  hearing model for checking). Switching friends swaps the clip (4.6 s, no reload). Thinking sounds are cached per
  clip. Tiers: best / high = cloned + emotion; standard (12 GB) stays Kokoro (small clone selectable). Setup
  downloads the Base model too. Spoken turns on the 3060 with it: first audio 3.9-4.8 s.
- **Fixes** (the user's 4090 tests of 2.1): models never unloaded when switching (keep_alive forever; the exit
  helper only knew the current ones; the "does it think?" check loaded a model just by choosing it): every model
  used this session is listed (runtime/models_used.json) and unloaded at exit, Apply unloads what's no longer used,
  the check doesn't keep models. No greeting / daydream without a microphone: the window's first message ("no
  mic") went out before its connection was open and was dropped; messages now wait; daydreaming no longer needs a
  microphone (window on screen). Settings kept the previous friend's idle video after switching. "Uses my name,
  then asks it": the getting-to-know reminder showed while About you had < 25 words; now only while empty. A
  garbled "reconnecting…" (since v0.1).
- **About you** after every reply (background, 1.5 s), with the user's prompt ("The User (Bob) is ...", lasting
  facts only; "The Assistant (name)" became the friend's name: the Rules say never call yourself an assistant), and
  a much shorter answer is refused (it had been emptied once). Tested 14 lines: name in at once, then age, job,
  wife; no example names leaked; the name used naturally, never in the third person.
- **Saving on close**: ⏻ Close (click twice) shows "Shutting down FriendAlly..." while every line not yet processed
  becomes notes / memories / About you, then the window (its own browser profile) and the app close together.
  Closing the window does the same. A second start waits for a copy that's closing, or opens a window to a running
  one (it used to error).
- **Prompts**: Rules gained "talk to the user, never about them in the third person" and the user's asking rule.
  Starter Poppy: the user's Rules (an adult-content refusal: tested twice, "NO! Please stop!") and Identity.
  A friend made from scratch is a copy of starter Poppy (settings, prompts, voice, identity with the new name).

### v2.3 — full screen, dark mode, reacting while you type (2026-10-20)
- Settings > App (moved to the top): **Full screen** (body.full: the video max size, object-fit unchanged so the whole
  video shows with bars; the sway / speech bounce / sleep tilt transform is off, as is the sleep dimming; captions
  over the video; header and footer fade after 3 s without mouse movement, not while typing or with the brain panel
  open; the window starts with --start-fullscreen; double-click toggles the Fullscreen API, which needs a click and
  is left on a page change, so with the tick on the first click goes full screen). **Dark mode**: html.dark / .light
  (chosen) else prefers-color-scheme; remembered in localStorage so pages don't flash. Both stored in config app.*,
  pushed to the open window ("prefs").
- **Typing**: the window sends what's typed (350 ms after a key) as "typing"; FriendAlly goes LISTENING (waking her),
  runs the live emotion on it (as for partial transcripts), and keeps her awake; 6 s without typing -> idle; Enter
  sends as before. Status says "reading…". Tested: "My dog died this morning" -> Worried, "...but I just won the
  lottery!!" -> Shocked.

### v2.3.1 — Mouth height (2026-10-20)
- The user saw the moving mouth often sit lower than her mouth in the idle video. The red dot (tracked mouth) and the
  blend are centred on her mouth, but MuseTalk draws its mouth at a fixed share of its crop, and FriendAlly places the
  crop assuming 70% of the way down (MOUTH_Y_RATIO); faces differ. New mouth look setting **mouth_y** (-0.2..0.2,
  a share of the crop's height; + = higher), a prep key like mouth size (re-prepares; plan name "-y+0.08"): the crop
  moves, the blend and red dot stay on her mouth. Settings: a Mouth height slider under Mouth size; the preview's
  yellow box moves with it before applying. Tested on Poppy (3060): +0.08 moved the generated mouth clearly up
  (re-prepare 42 s).

### v2.3.2 — the mouth moves inside the blend; full-screen side panel (2026-10-20)
- Mouth height (2.3.1) moved MuseTalk's crop, hoping MuseTalk then draws the mouth higher: it worked on the 3060 for
  Poppy but not on the user's 4090 (the yellow box moved, the mouth didn't). Replaced with the user's idea: slide the
  generated face inside the blend before blending (cv2.warpAffine, edges replicated, hidden by the blend's fall-off),
  so the mouth lands where you put it and the blend edges stay. mouth_dx / mouth_dy (-0.4..0.4 of the face's width /
  height, + = right / up), not prep keys: shows at once, no re-preparing. Blend area preview: blue dot = where the
  mouth will appear, red dot on top = where MuseTalk draws it. mouth_y is gone (old values are ignored). Tested:
  +0.06 moved Poppy's mouth up to the blue dot, the blend unchanged.
- Full screen with room beside the video (body.side, free side >= 260 px): captions and a taller typing box (150 px,
  textarea: Enter sends, Shift+Enter new line) on the left, all buttons bottom right (mic next to the brain);
  narrow windows keep the overlay. Tested at 1920x1080.

### v2.3.3 — steady emotions while typing and talking (2026-10-20)
- Reproduced with the user's examples (a birthday, then a sad boy), typed at ~6 characters a second, logging the
  emotion video every 250 ms. Found: (1) the window reported typing only after a 350 ms pause, so during steady
  typing FriendAlly heard nothing for 6+ s and went idle (8 times in 75 s): now at least twice a second; the
  server's typing timeout is a 60 s safety net; (2) every return to "listening" restarted from her old mood and the
  5 s hold kept that video up: the first new live emotion of a message now shows at once; (3) checking twice a
  second made mixed text flip happy / sad every half second: the emotion is checked at most every 1.5 s while typing
  (late words get one catch-up check), and during a turn (typing or talking) a feeling never drops to neutral and a
  different feeling has to come back twice in a row (the final emotion is free). After: Surprised / Excited through
  the birthday, Sad from "lost his toy" to the end; spoken: Happy all through, then Sad all through.
- Typing stopped without sending: the emotion video plays to its end (loop off), then idle (no video: 15 s).
- The window's scripts and styles are fetched fresh: /static is no-cache, and pages address them with ?v=<version>
  (a test window had kept an old app.js after an update).

### v2.3.4 — type without the mouse; no SoX message (2026-10-21)
- Full screen: after Enter the box faded and typing didn't bring it back (only the mouse did). Any printable key
  (no Ctrl / Alt / Meta, not already in a field) now shows the controls and focuses the box before the character is
  typed, so it lands there. Tested with real key presses: "h" pressed with nothing focused -> the box shows "h";
  after Enter and the fade, "ok" -> the box shows "ok".
- "SoX could not be found!" at start: the qwen-tts package imports the `sox` library (only its 25 Hz tokenizer uses
  it; FriendAlly's 12 Hz voices never do), which runs `sox -h` at import. Without SoX installed, a quiet stand-in
  module is put in place first (adapters/tts_qwen.py), so nothing is printed.

### v2.4 — the Current situation, roles, better memories (2026-10-22)
From the user's upgrade spec (memories, role confusion, past vs present, repeats). Agreed choices: the situation is
asked in the same request as the final emotion and Imagine; it replaces Notes completely; Rules were A/B tested; the
Identity and About you use a one-line-each form.
- **Current situation** (new step, core/situation.py): Previously / Currently / Future plans, each with how long ago
  it was noted, from the roles, the situation so far and the last 60 lines, updated every turn in the end-of-turn
  call (emotion + Imagine + situation). Who to believe: the user, then the roles, then the situation, then the
  friend's own words (which can add a request or plan, never what is happening). A suggestion stays a plan;
  "okay" / "so..." change nothing; small details (clothes, aches) are left out. The answer is `changed` + the three
  parts (empty when nothing changed, to save time). A part that moves to Previously is queued for Memories.
  Settings > Memory shows it, with *Clear the situation*.
- **Reply**: Rules · YOUR ROLE (Identity) · THE USER'S ROLE (About you) · emotion · CURRENT SITUATION · THINGS YOU
  REMEMBER (the past; they name you and the user: "Mia is I, Steve is you") · the last 8 lines as chat · "Respond to
  this message:". Memories are no longer turned into "you" (the "you" option is gone). `{user_name}` /
  `{User_name}` come from About you ("Name: Steve"), else "the user"; conversation lines are labelled with the
  user's name once known (a small model gave "User: my cat" to the friend).
- **Memories**: the user's selective prompt (what to remember / not / how to write it: one to five sentences in
  the third person with names, who did what to whom, tense), from what finished in the situation and the lines
  leaving the memory window (`recent_turns`, now 80), with related stored memories shown. The roles are in the
  instructions part ("never a memory"): in the request they were turned into memories. A new memory nearly the
  same in meaning as a stored one is skipped (`memory.duplicate_similarity`, 0.9: "Steve says chocolate ice-cream
  is the best" 0.905 vs "Steve loves chocolate ice-cream"; the strawberry change 0.849, a sister 0.778). A memory
  that only repeats the roles is skipped by the program too. Sleep tidy finds related memories by meaning as well
  as words, keeps the new length, and merges a change ("no longer likes chocolate, now strawberry") — the merge
  guard had refused it ("ice-cream" vs "ice cream"); it now splits hyphens and compares word stems.
- **About you**: Name / Gender / Age / Role / Description / Preferences / Relationship, one line each. An empty
  profile is shown as the form with "unknown" (with "(empty)" the model answered just "Steve", unchanged); the
  profile comes before `changed` in the answer; learning the name always counts; an all-"unknown" form isn't
  saved; the lines are kept (they used to be joined into one paragraph).
- **Rules A/B** (concise draft vs the user's Poppy Rules, new steps, same scenarios): both passed every check; the
  user's Rules read more naturally (the draft gave "Hold on tight, you idiot!", "Just telling me I'm a mess
  today"), so they are the built-in default now (without Poppy's adult-content line, which stays in hers), with
  the 2.4 heading names (YOUR NOTES and ABOUT THE USER renamed).
- **Identity**: Poppy's starter identity in the one-line-each form (shown to the user; an existing Poppy keeps hers
  until it's pasted in); a friend made without a template gets the same form.
- **Upgrading** (every load, so old friend files can still be imported): a friend's steps from before 2.4 go into a
  save slot "Before 2.4" and the friend gets the new ones; their Rules keep their words with the headings renamed;
  notes_max goes, and 40 lines becomes the 80-line memory window. Where we left off only runs if the Greeting uses it.
- **Bench** (tests/consistency_eval.py, qwen3.5:4b, RTX 3060): scenarios A-L from the spec with a made-up pair of
  skaters (Mia / Steve) and a hairdresser pair for K; old prompts vs new, several runs. Final: situation 8/8
  scenarios; replies: old G 0/2 (said "Steve lifted me" to Steve), new all passed but one borderline ("be careful
  lifting me again" after the workout); memories H, I, J, L all pass (before the fixes: H, J, L failed). A 21-turn
  live conversation (training, home, dinner, a film): no role slips or repeats in any version; the situation
  follows training -> home -> cooking -> dinner -> film (before tuning it stuck at dinner, and kept the friend's
  "cold rink shoes"). End-of-turn call 1.65 s -> 2.27 s with the situation (RTX 3060; about +0.3 s on a 4090).

### v2.5 — robust emotions, separate imports, a friend's own brain, fixes from the 4090 tests of 2.4 (2026-10-22)
- **Emotions section**: nothing is saved until **Update emotions**, which saves the whole section at once
  (emotions, strengths, default emotion, videos, crossfade, sound) and shows it again from what was saved;
  *Back to what's saved* and a "Not updated yet" marker; leaving with changes asks first. Strengths and the default
  moved here from the main Save (which now never touches emotions: it held an old copy). The strength drop-downs
  follow the list while it's typed; a strength renamed in place keeps its rows. An "All strengths" row only shows
  when it has a video or nothing else shows that emotion (an "angry / All / idle" row appeared by itself).
  Found too: an old 2.x migration ran at every start and replaced any strength list containing "strongly" with
  the default three; it now only touches the exact old four-strength list.
- **Importing**: *Prompts* never touches emotions (it brought in the other friend's strengths, default and
  emotions, breaking the video links). *Emotions & videos* is one part and replaces the whole emotion setup with
  the file's (it used to merge links, so importing a backup didn't restore one). Tested on a copy: prompts
  import -> emotions identical; videos import -> strengths, emotions and links as in the file.
- **Live emotion step** (the user's version): both roles above the line (reused by Ollama between the quick
  checks while typing), the Current situation, 6 lines, the previous emotion, what the user is saying now
  (counts most), "be as normal as possible". The emotion and strength lists are now shown in the prompt: the
  answer is forced into the list, and without seeing it the model began "delighted" / "proud" and was forced
  into "disgusted" / "pouting" (the user's "disgusted while typing about my writing"). tests/emotion_eval.py:
  2.4 9/10, 2.5 10/10; typing "Today my writing went really well..." word by word: 2.4 neutral -> disgusted ->
  excited / pouting, 2.5 hopeful -> happy; strengths now vary (dog died: intensely sad; job: intensely happy;
  before everything was "moderately"). The end-of-turn call is unchanged (2.2 s on the 3060).
- **Names in prompts**: `{assistant_name}` and `{user_name}` (from About the User, else "The User"); `{name}`,
  `{User_name}` and `{assitant_name}` still work and saved prompts are rewritten to the two names on load.
- **Prompt Builder**: Ctrl+Z / Ctrl+Y (Ctrl+Shift+Z) undo / redo any change (typing in one go is one step);
  "Simple text", "User currently saying"; *About you* is **About the User** everywhere, and its box moved to
  Character under Identity (Add entry: Identity, About the User, Rules).
- **About the User**: Save keeps the lines (it joined them: "Name: Steve Gender: male").
- **A friend's brain**: llm / subconscious / sleep / recall models are friend settings (exported, imported with
  Prompts). Switching friend unloads the last friend's models and warms the new ones; a model this computer
  doesn't have: "Friend's model not available. Download and change?" (downloads, then switches) or keep the
  current brain (saved to the friend).
- **Closing**: the mic is stopped and audio / typing ignored from "Shutting down", so she can't answer while it
  saves.
- **Graphics memory**: the window decodes videos on the processor (`--disable-accelerated-video-decode`;
  Settings > App to turn off), so emotion / sleeping videos don't need graphics memory. A clip that doesn't play
  is retried once and logged (`VIDEO-ERROR`). The voice failing (out of memory) used to end the turn half way,
  leaving "talking" with no voice: now the rest of the reply is shown as captions and the turn ends normally
  (`TTS FAILED` in the trace). Help and the guide explain the shared graphics memory.
- **docs/LipSync_Integration.md**: what a new lip-sync engine needs to slide in (MuseTalk's protocol, must-haves,
  would-be-greats such as talking over any emotion video).

### v2.5.1 — the exact spoken words go to the lips (2026-10-23)
- For the new lip-sync engine being built on the 4090: every `speak` command now carries `text` (the whole
  sentence the chunk belongs to, exactly as given to the voice), `sentence` (its number in the reply) and `part`
  (the chunk's number within the sentence; 0 = it starts here); thinking sounds are sentence -1 with their own
  text. MuseTalk ignores them. The lip-sync source files, an example look and a friend-folder layout were copied
  to C:\MuseTalk2 (with an index README) for the 4090 computer.

### v2.5.2 — the lips start even when their port is taken (2026-10-23)
- 4090 test of 2.5: "Starting lip-sync…" in red for ever. The trace: the worker loaded, then couldn't open port
  8766 ("only one usage of each socket address") and quit; the watchdog's restart hit the same. Not an old
  FriendAlly worker (those are stopped first): another program was listening on 8766 (likely the new lip-sync
  engine being built, which the integration notes told to use 8766).
- FriendAlly now checks the port first and uses the next free one (up to 30 on), passing it to the worker; the
  program holding the port is named in the log and trace. Tested with 8766 held by another program: the worker
  ran on 8767, prepared Poppy's idle video, and the greeting, thinking sounds and a reply all got their mouth
  frames (0 late).
- If the worker still can't start, the status next to Save says why ("Lip-sync couldn't start: ...") instead of
  "Starting lip-sync…".

### v2.6 — MeYouTalk, a second lip-sync engine (2026-10-23)
- The user's own engine (MeYouTalk v1.1, built on the 4090: a prepared picture library of the friend's mouth
  shapes, timed by the Qwen3 forced aligner, ~1.9 GB graphics memory) sits next to MuseTalk. It lives in its own
  folder next to FriendAlly (`MeYouTalk-v1.1\`, gitignored: models and avatar packs aren't for the repo) with its
  own `.venv-qwen` (its installer; Python 3.11 added under `.python\` here).
- Settings > Lip-sync > **Engine**: MuseTalk, or MeYouTalk where a mouth pack exists (MuseTalk for any other
  friend, with a note saying why: not installed, no pack for this idle video). Packs are found by the idle video's
  SHA-256 recorded in each calibration (`core/meyoutalk.py`): `<friend>\lipsync-library\`, then the engine's
  `assets\<pack>\avatar-calibration.json` or `<name>-avatar.json` + `assets\<name>-mouths*`. Poppy's starter idle
  matches `poppy-mouths-v2` (standard); Sarah's `sarah-mouths-v11` (standard / transitions). Switching friend
  restarts the worker when the other engine is needed.
- `core/lipsync.py`: the engine's own interpreter / script / install check; launched with `-u --port --parent-pid
  --lip-fps 0`; no process sweep for it (the MuseTalk sweep now matches only this install's own worker path:
  MeYouTalk's worker has the same file name); `load` with library, calibration, quality and a load_id (old loads'
  events ignored); the whole `ready` kept (engine, quality, offset 0, recommended lead, look defaults...); `unload`
  before stopping. Its Qwen helper exits with the worker: checked after closing FriendAlly and after switching
  engine in Settings (no MeYouTalk process left).
- **Exact words**: for MeYouTalk each sentence's voice pieces are joined into one clip, sent to the window and the
  lips once, with `text_scope: "audio"`; an interrupted or failed sentence is dropped, never sent half. Thinking
  sounds are primed and spoken with their text; Kokoro's pronunciation markup (`[Mm](/ˈəm/)`) is turned into the
  word, and "tree-house" into "tree house" (the aligner rejected the sentence).
- Window: MeYouTalk starts with its recommended 3 s lead, adapting 1.5-6 s; its primed thinking sounds use 0.6 s.
  Each engine has its own timing (MuseTalk -300 ms, MeYouTalk 0 ms) and its own look per video
  (`<video>.meyoutalk.look.json`, starting from the engine's neutral look); the mouth position / size controls are
  hidden for MeYouTalk (calibrated); its Settings preview is a held mouth shape, no voice sample.
- Tested here (RTX 3060): MeYouTalk's installer and its own WebSocket self-test passed (first frames 0.6-2.9 s);
  in FriendAlly, Poppy (standard) and a test friend with Sarah's idle (transitions: 2-6 in-between shapes per
  sentence) talked with mouth frames 0.37-1.4 s after asking, 0 late. Found for the engine: a word it has no
  pronunciation for ("treehouse", "uhm") costs the whole sentence its mouth; FriendAlly can't fix that on its side.

### v2.7 — one download with both lip-sync engines: MeYouTalk inside FriendAlly, mouth packs made in Settings, model licences (2026-10-24)
- **One environment**: MeYouTalk now runs in FriendAlly's own `.venv` (Python 3.12, transformers 5.15.1) with the
  transformers-native aligner `Qwen/Qwen3-ForcedAligner-0.6B-hf` (~1.8 GB, downloaded by setup into
  `MeYouTalk\models\`), pip PocketSphinx 5.0.4, opencv and imageio-ffmpeg. No `.venv-qwen` needed
  (`core/meyoutalk.py: shared_env`); the engine folder is `MeYouTalk\` next to FriendAlly (its own git repo, MIT,
  to be published separately). transformers stays at 5.15.1: 5.20 breaks Qwen3-TTS (MimiConfig `rope_theta`).
- **The text is the authority** (MeYouTalk `spelling.py`, `text_timing.py`, `qwen_timing.py`): every word gets mouth
  shapes from its spelling (override > dictionary > numbers > compounds > spelling rules); the aligner only gives
  timing, matched by letters; a word it couldn't time gets a short default slot. Unknown words ("treehouse", "uhm")
  no longer cost the sentence its mouth. MeYouTalk's 55 tests pass in FriendAlly's environment.
- **Model licences**: setup lists every model it will download, where it comes from and how to find its licence,
  with FriendAlly's notice (third-party models, the user's responsibility, non-commercial research project), then
  asks 1 = agree / 2 = stop before downloading anything; `--accept-licences` for unattended runs. Settings reminds
  on every model choice; Help > Third-party models (`docs/THIRD_PARTY_MODELS.md`). FriendAlly never states what a
  licence says (`core/model_licences.py`: name, use and source only).
- **Make a mouth pack** (Settings > Lip-sync, with MeYouTalk chosen): the idle video's first frame with two dots on
  the lip corners. A face-landmark detector (face-alignment, checked for sense: angle, width, nose position) places
  them for real faces; drawn faces are dragged by hand (Poppy: the detector rightly refuses). "Make the mouth pack"
  downloads Qwen-Image-2.1 once (~33 GB, after ticking the licence box), frees the graphics card, runs
  `MeYouTalk\image_creator\create_pack.py` (12 poses + 10 in-betweens, NF4 + offload for 12 GB cards, calibration
  with automatic nose tracking), keeps the previous pack as `lipsync-library.old-<time>`, and restarts lip-sync.
  Setup offers the model as an opt-in on 12 GB+ cards. The downloader restarts itself when Hugging Face stalls
  (seen here: no bytes for minutes, no error).
- Tested here (RTX 3060): calibration on Sarah's video found the lip corners within 2.5 px of the accepted pack
  (nose tracking 0.98); Poppy with dragged corners tracked at 0.95; the Settings box detect / drag / licence checks
  work. Full packs made on the 3060 (12 shapes + 10 in-betweens, 40 steps): **16 minutes** (40 s loading, then
  42 s a shape), graphics memory peak 10.6 GB of 12 (whole system), computer memory peak 18.2 GB (tight for
  16 GB computers). Sarah's (automatic corners) matches the accepted `sarah-mouths-v11` shape for shape (mean
  difference ~9/255, mostly a slightly smaller framing) and renders the same mouths at the same moments. Poppy's,
  made from Settings with dragged corners: the job freed the card (Ollama and the lip-sync worker), made the pack,
  and lip-sync and the brain came back with it; she talks with it cleanly. Her EH opens nearly as wide as AH.
  The model download needed its own resumable downloader (`download_models.py`, "Download Mouth Model.cmd"):
  huggingface_hub restarts an interrupted file from zero, and on this line (stalls every 10-20 min) the 5-10 GB
  files never finished. torchvision 0.26.0 joined the main environment (Qwen-Image-2.1's processor needs it).
- **Mouth movement (dissolve)** for MeYouTalk (Settings > Lip-sync, part of the video's look, no restart): a new
  mouth picture fades in over its own length in frames, up to *N frames*, with *Ghost %* of the previous picture
  (whatever was showing) left on its last fade frame; on longer shapes the remainder keeps fading at the same step,
  and the ghost scales the fade (adding it would freeze a shape's first frame at 100%). 4 frames / 10%: a 1-frame
  shape keeps 10% of the previous mouth, 3 frames 70/40/10%, long shapes 77.5/55/32.5/10/0%. Before: Standard
  faded over a fixed 50 ms (about one frame, a random mix), Transitions over at most 10% of a shape (usually a hard
  cut). Compared on Sarah and Poppy (today, 2/20%, 3/10%, 4/10%, 4/33%): 4/33% never lets shapes form fully; 3/10%
  is the provisional default.
- **Qwen-Image-2.1-Turbo is the default mouth-shape model**: Qwen's 8-step checkpoint as unsloth's GGUF of its
  transformer, Q6_K for 12 GB cards and Q8_0 for 16 GB+ (its text encoder is bit-identical to the base model's and
  its VAE the same weights, so those come from Qwen-Image-2.1; the base 40-step transformer is downloaded only for
  `--best`). Download about 25 GB (was 33). Sarah on the 3060, 22 shapes: Turbo Q6_K 8.8 min, graphics peak
  10.0 GB; Q8_0 7.3 min, 11.2 GB; base 40 steps 16.2 min, 10.6 GB. All three match the accepted pack equally
  (Turbo's lips a little pinker and glossier). Needed: the `gguf` package, and a fix for diffusers' GGUF loading
  (the text RMSNorm's BF16 weight arrived as raw bytes). Third-party list: Qwen-Image-2.1-Turbo and unsloth's GGUF.
- **One download (after the 4090 tests of 2.7-test1..3)**: the test builds came as two zips and failed on a fresh
  install (MeYouTalk's Rhubarb folder, its pronunciation dictionary and timing guide, was never installed: every
  load crashed and the lip-sync kept restarting). Now MeYouTalk ships inside FriendAlly (`MeYouTalk\`, trimmed to
  the runtime: 48 files, 20 MB, MIT; the development copy with reviews and test media lives outside the repo for
  the later standalone engine), and setup installs everything for both engines: Rhubarb Lip Sync 1.14.0 from its
  official release (SHA-256 checked) and the aligner. The dictionary falls back to pip pocketsphinx's copy.
  Setup ends with the optional downloads (`--mouth-model fast|best|no`, `--idle-models yes|no`, also passed
  through `setup.bat <tier> ...`): the mouth-shape model and the idle-video studio; download_mouth_model.bat and
  download_idle_video_models.bat get them later. MuseTalk stays the default engine.
- **Fast mouth-shape model = ~17 GB**: unsloth's FP8 text encoder (the same 750 tensors, the big ones in FP8,
  upcast on load) replaces the 17.5 GB full-precision one. Sarah, 22 shapes on the 3060: 9.8 min, graphics peak
  10.0 GB; shapes within 0.1-0.6/255 of the full-precision encoder's (FV 1.6). Best = the whole Qwen-Image-2.1
  (~33 GB, 40 steps).
- **Settings > Lip-sync** shows only the chosen engine's options as soon as it is chosen (MuseTalk's quality,
  frame rate and four Advanced options hide for MeYouTalk; picture quality stays: both engines use it).
  **Mouth pack**: red (left) / blue (right) lip-corner dots at 50% opacity, starting where the friend's pack is
  (read back from its calibration), a Mouth size slider, *Move the mouth here* (re-places the pack in seconds:
  create_pack --calibrate-only --base-calibration keeps its mask and pictures; a pack that came with MeYouTalk is
  copied to the friend first; the previous position is kept), and *Make a mouth pack* with the Fast / Best choice.
- Checked: a fresh folder from the release zip, `setup.bat standard --accept-licences --mouth-model no
  --idle-models no`: setup complete with no notes; first start adds Poppy and runs MuseTalk; switching to
  MeYouTalk in Settings loads Poppy's pack and she talks with it (first frame 0.5 s).

### v2.7.1 — fixes from the 4090 test of 2.7: a new friend's mouth pack, the blend shape, the mic (2026-10-25)
- **A new mouth pack wasn't used until FriendAlly restarted** (the mouth tiny, preview errors): while a pack is
  made the lip-sync is stopped on purpose, but the watchdog took that for a hang after 2 minutes and restarted it
  mid-job, as MuseTalk (the friend had no pack yet) with MuseTalk's default look (Poppy's: mouth size 0.4,
  her mouth zone), which is tiny on a close-up human face. The watchdog now leaves the lip-sync alone while a
  mouth pack or an idle video is being made, and the job ends with a full restart that chooses the engine again.
  Checked with a new friend (Sue: a new idle video, MeYouTalk wanted, no pack): during the 10-minute job no
  restart; afterwards MeYouTalk with her pack, no restart of FriendAlly needed. MuseTalk's preview no longer uses
  an empty voice sample (a voice still loading after the job gave `torch.cat(): expected a non-empty list`).
- **Head movement**: Sue's idle moves 21 px, past the nose tracker's 20 px search, so her pack failed ("No nose
  area tracks reliably"). The pack maker widens the search (20, 32, 48 px) when needed and saves it in the
  calibration (Sue: 32 px, worst match 0.97).
- **MeYouTalk's blend was always a circle**: custom shapes were sized against the whole video frame and then
  clipped to the pack's circular blend ("Keep inside the face outline" used it as the outline). Now sizes are
  fractions of a face box from the pack's calibration (2.6 mouth widths wide, like MuseTalk's face), and a custom
  shape can use the pack's whole picture crop (a soft edge where it ends). Automatic stays the pack's own blend.
- **The mic stays muted** when Settings is opened and closed (remembered in the window).

### v2.7.2 — full screen: FriendAlly's own title bar, double-click, the brain panel; new friends' lips (2026-10-25)
- **Title bar in full screen**: the window starts full screen the browser's way (`--start-fullscreen`), whose
  own bar (minimise, window, close) slid down late and cut its icons. FriendAlly's own bar now appears the moment
  the mouse touches the top edge (48 px, icons 11-37 px: nothing cut) and goes when the mouse leaves it:
  *Minimise*, *Window / full screen* and *Close* (closes at once; the ⏻ button still asks twice). A page can't
  minimise its window or leave the browser's full screen, so FriendAlly does it (`core/window_control.py`: finds
  its window by its private profile; minimise through Windows; full screen by F11, sent only while FriendAlly's
  window is in front and not minimised). In a normal browser tab the page's own full screen is used instead.
- **Double-click your friend**: the window full screen or back, like the bar's middle button (the Settings > App
  full screen option is not changed).
- **The brain panel** sits on the right in full screen (it covered the conversation on the left).
- **New friends' lips** start on MuseTalk's automatic mouth position at its own mouth size (was Poppy's look:
  her zone and a 0.4 mouth, tiny on a close-up human face). Poppy keeps her own look (her look file).
- Checked on a real FriendAlly window (Edge, this PC): full screen on and off, minimise; the bar's look and
  hover in the browser pane.

### v2.7.3 — "All strengths" emotion videos with renamed strengths; symbols the voice can't say (2026-10-25)
- **Emotion videos**: with a friend's strengths renamed (Poppy's: slight / normal / insane), only emotions with a
  video per strength played; "slight sad" didn't find the "All strengths" Sad video, because the page stripped
  only the default strength words (slightly / moderately / strongly / intensely). It now uses the friend's own
  strength words (and the defaults). Checked against the friend export that showed it (PoppyVideoIssue).
- **The voice gets letters, numbers and " ' : ; , . / ! ? - only**: every other symbol becomes a space and double
  spaces become one (curly quotes, long dashes and the ellipsis character first become their plain forms). Before,
  anything in *asterisks*, (brackets) or [square brackets] was dropped as a stage direction, so a film title in
  Markdown (*The Network*) was skipped. The lip-sync gets the same text; the captions keep the reply as written.

### v2.7.4 — what the voice is given, from tests; Poppy2's memory settings as the defaults (2026-10-25)
- **Tested both ends before deciding the symbol clean-up** (2.7.3's "plain punctuation only" rule turned out
  harmful):
  - The brain (tests/symbol_eval.py, Poppy2, qwen3.5:4b, 20 questions inviting symbols: films, percentages,
    money, times, temperatures, recipes, lists, emoji, actions, an email): no stage directions at all (even
    "do a little action" gave "My smile just got wider for you!"), numbers mostly as words ("three dollars",
    "seven o'clock", "twelve"), no %, $, degrees or emoji (even when asked for one). The only symbols:
    *asterisks* around titles (6), one aside in brackets, one &, one @.
  - The voices (tests/tts_symbols.py, Kokoro and Poppy2's Qwen3-TTS clone, Whisper writing down what was said):
    both say *The Network*, 80%, $5.50, 25°C (the clone: "degrees Celsius"), &, @, #1 (the clone: "number
    one"), long dashes, ellipses, curly quotes, years and big numbers correctly as written; the blanket rule
    broke %, $, degrees, &, @ and #. Raw emoji are read out ("smiling face with smiling eyes") or become words
    ("Peace!"); "10/10" is wrong either way (rare).
  - So the voice now gets the reply without emoji and without Markdown marks (*, _, `), keeping the words
    inside; everything else as written. Before 2.7.3, anything in *asterisks*, (brackets) or [square brackets]
    was deleted as a stage direction: film titles and her asides ("(wait, that's later)") went unsaid.
- **Poppy2's memory settings are the defaults**: memory recall needs a confidence of 0.75 (was 0.5) and the
  smart search looks at the last 8 turns with 15 keywords (was 1 and 6), for every friend without their own
  setting (config.default.yaml) and the starter Poppy. Her emotion strengths (slight / normal / insane, happy
  by strength) stay hers: the starter keeps no strengths and happy, laughing and love as separate emotions
  (laughing isn't just very happy). Her prompts were the built-in ones already.

### v2.7.5 — full screen with only FriendAlly's own title bar: Chrome first, Edge in kiosk mode (2026-10-25)
- In browser full screen Edge slides its own title bar down when the mouse rests at the top (cut off with display
  scaling; it took the top edge away from FriendAlly's bar, which then didn't come back). Photographed on this PC:
  Edge browser full screen shows it; Chrome browser full screen, Edge kiosk mode and the page's own full screen
  don't; making Edge's window borderless through Windows doesn't help (Edge draws the bar itself).
- So the window opens in Chrome when it's installed (browser full screen; F11 switches), else in Edge in kiosk
  full screen (--kiosk --edge-kiosk-type=fullscreen), which F11 can't leave: the window/full-screen switch (the
  bar's middle button, a double-click on your friend) reopens it the other way (2-3 s; the page reconnects; the
  closed window doesn't count as FriendAlly closing). FRIENDALLY_BROWSER=chrome / edge chooses.
- Choosing a window is remembered: the "first click goes full screen" (after Settings) no longer undoes it.
- Checked on real windows here: Chrome and Edge each full screen with only FriendAlly's bar at the top edge
  (icons whole), window and back twice, minimise; FriendAlly kept running through Edge's reopens.

### v2.7.6 — the browser's own full screen plus FriendAlly's three small icons; closing the window ends FriendAlly (2026-10-25)
- 2.7.5's Edge kiosk mode and the hover-to-show bar are gone (on the 4090, in Chrome, the bar hid for good once
  the browser's own exit button took the top edge). Now both browsers use their own full screen as it comes (its
  exit button, bars, Esc and F11), and FriendAlly adds three small icons at the top right whenever the window is
  full screen (no hovering: always there, dim, brighter under the mouse, the close one red), just above the
  status: Minimise (FriendAlly asks Windows), Window (F11 pressed for the window; a double-click on your friend
  does the same) and Close (FriendAlly's own close). Chrome is still preferred.
- The switches felt slow (~1 s): FriendAlly searched every process for its window on each click. It now remembers
  the window; in Chrome a switch is done before the click is (Edge's own animation: ~0.8 s to a window).
- Closing FriendAlly's window ends FriendAlly with a visible console too (before, only with a hidden console; a
  visible one kept the server running for a next window): the conversation saved, the lip-sync workers stopped,
  the window's browser closed, Ollama's graphics memory freed. A reload or Settings doesn't count (8 s grace).
- Checked on real Chrome and Edge windows here: the icons there at once, Window / double-click / Minimise, and
  Edge's bar didn't slide over the icons with the mouse resting on them.

### v2.7.7 — plain-language explanations in Settings; Settings no longer bounces back during startup (2026-10-25)
- Settings > Brain and Memory: every number that wasn't explained gets an ⓘ in plain words (what it does, what
  higher and lower do, a good middle value): max sentences, reply token limit, temperature, memory window, recall
  threshold, max recalled memories, candidates, turns read, search words, the similarity cut-off (no more "cosine
  similarity"), sleep tidying, duplicate skipping. The memory presets hint matches the 0.75 default.
- Clicking Settings while FriendAlly was still starting could land back on the main page (the start-up "reload"
  cancelled the trip); a page on its way out ignores it now.

### v2.7.8 — privacy: no conversation in the logs; the window's browser stops downloading extras; disk and memory checks; plainer Settings (2026-10-25)
- Privacy: what was said, the friend's Identity, About the User, the Current situation and memories are kept only
  in the friend's own folder (what Export carries). The trace (core/trace.py) writes every data value as "Text
  redacted for privacy" unless its key is in SAFE_KEYS (model, options, schema, config, emotion, timings, reports);
  LLM messages keep their roles, not their text. Notes that carried text (typed messages, ignored transcripts,
  memories added / skipped / kept, daydream questions, memory searches, a dropped reply) now carry counts and ids.
  friendally.log no longer has the heard text or the reply. On the first 2.7.8 start, older traces are deleted and
  the said / replied text is taken out of friendally.log (once: runtime/trace/.private_text_removed).
- The window's browser: launched with --disable-background-networking, --disable-component-update and the
  optimisation-guide features off, so it no longer downloads components, its own AI models and shopping /
  suggestion data into runtime/window_profile (390 MB here; a fresh Chrome profile 84 -> 24 MB). What it already
  downloaded is deleted when the window opens (only while no window uses the profile): 390 -> 67 MB.
- Disk space: the mouth-shape and idle-video downloaders stop before starting when the drive is too full (what's
  still to download + 2 GB), with how much to free; the Settings job shows the message. Settings' "Make the mouth
  pack?" box warns with under 20 GB of memory (RAM) or too little disk space.
- Settings text: the rest of Settings in plain words, trimmed (lip-sync, voice, daydreaming, embedding, prompts);
  the numbers and file names that went are in the README. Fixed: the console hint (closing the window always
  closes FriendAlly now), Start fresh's backup is in the friend's data\old_<date> (not runtime), Remove says how to
  forget a friend for good. README: a Privacy section.

### v2.7.9 — recall back to v1.9 levels; two dates on each memory; lines leave the memory window in batches; closing can't hang (2026-10-26)
- Recall had fallen from 14-16/30 (v1.9) to 8-10/30 (tests/recall_scale.py: 30 planted memories among 2,000,
  embeddinggemma, qwen3.5:4b, RTX 3060 12 GB). Found by A/B runs (scratchpad scripts; each on a fully fingerprinted
  copy - the benchmark's vectors were for an older card, and the app fingerprints only 64 a turn, so a cold run
  under-counts):
  - Since 2.4 the imagined thought was asked in one request with the Current situation (and the emotion step, which
    shows the situation too): it took up what the situation said ("The user is sitting on the couch talking to
    Poppy", the last topic again: "My arm still aches" -> "The user is missing their grandpa"). Now Imagine is its
    own request with nothing else in it; then search, Judge, then the Current situation (its own request), then the
    final emotion (its own request, after the situation so it sees what changed). Asked together, the situation
    also missed changes ("we're at the creek now", "goodnight" kept "flipping pancakes"); apart costs ~0.15 s
    (1.27 + 0.40 s vs 1.53 s).
  - The 2.x Imagine wording ("instantly comes to mind", "exactly as specific as what was said") restated what was
    said or became "Poppy remembers a time when...": v1.9's wording is back ("the memory about the user ... would
    most want to recall to answer"), with the names, a line for questions about the friend's own life, and search
    words a memory would contain (the list of kinds was copied as "people, events, feelings").
  - Same settings, situation out of the call: today's wording 10/30, v1.9's 17, v1.9 + names + words 14, + the
    friend line 15 (19 found). Card format, 6 search words: no difference; threshold 0.5 instead of 0.75: +3 (a
    personality setting, unchanged).
  - Final code: 15/30 recalled, all 15 found kept, 3.75 s per turn (Imagine, search, Judge, situation, final emotion; 2.7.8: 8/30, and its wording alone gave 10/30 even with the situation taken out). Live, typed: 5.3-6.6 s from the end of the message to the first audio on the 3060.
  - Tried and left out: the situation after your friend speaks (a Brain choice, built and tested live: a quick
    answer waited for it while memory making ran too, and the next turn hit the 6 s limit with no Judge and no
    final emotion: 0 memories, 6.8 s); the Judge seeing "(made 3 days ago)" and "Ignore the dates unless two
    memories disagree. Then the newer one is more likely true: score it 0.1 higher" (with several alike - the
    user's sisters Ann, Kai, Leo... - it scored them all 0.5 or 0.0 instead of the right one 1.0; dates stay an
    unticked option on the Memories found entry). A failed Imagine no longer leaves last turn's thought in place.
- Settings > Memory laid out in the order recall happens: 1. the imagined thought (search words, now 4), 2a. find
  by meaning, 2b. find by words (what a word search is: any word matches, more words rank higher, rare words count
  more), 3. the Judge, then making and tidying memories. "Turns it reads" went (Imagine's Conversation entry sets
  it). Defaults: sleep tidies the last 4 hours, 10 at a time; skip a new memory 0.8 alike. A friend's saved values
  stay as they are.
- Two dates on each memory: made_on (new column, never changes; old memories start with their memory_time) and
  memory_time = last recalled, refreshed only when the memory reaches the reply (pipeline.memories_used; it was
  refreshed for everything the Judge kept). Forgetting drops the memories recalled longest ago; sleep tidies what
  was made recently and a merge keeps the newer made_on.
- Memory > Newer memory bonus (0.08): after the Judge, all of it to the newest memory found (by made_on), none to
  the oldest, equal steps between; memories made at the same time get the same (one alone: none). Not capped at 1;
  counts toward the threshold. The trace shows the Judge's score and the bonus apart.
- Memory > At most is the master: the reply's Memories entries no longer have "at most 2" (blank = all the Judge
  kept); a prompt can still set fewer.
- Lines leaving the memory window: Brain > Lines leaving at once (6). Nothing leaves until there are 6 (it was 1-2
  lines after each reply once the window was full: memories made from half an exchange); closing still saves
  everything. Prompts > Memories, the Leaving entry: "plus 2 earlier lines, only to understand them" (marked
  "already remembered, make no memories from them").
- Prompts: both named the same way in every step ("The User, {user_name}", "the Assistant, {assistant_name}"; with
  no name known "The User, The User" becomes "The User"); the Judge in the user's words. Any step can add the
  conversation, the Current situation, the emotion and the date (filled in when the step doesn't have them,
  pipeline.COMMON), and Identity / About the User; what only some steps have is shown greyed. "The thought" is
  "The imagined thought". The card has examples. The step order is unchanged. Friends' saved prompts (every step
  is saved) are brought up to date once, only where they still say the old words; an unedited Imagine gets the new
  one (prompts.json "upgrades").
- Closing (from the 4090's trace: the PC slept, the window's connection dropped, on waking FriendAlly began to
  close, the save hung on a model call after the wake, and a second Close was ignored): FriendAlly no longer takes
  the window as closed while its browser window still exists; a 2-minute limit closes it however shutdown gets
  stuck; "Close without saving" on the Shutting down screen; Close again while saving closes at once (both tested).
  A window that reconnects during shutdown is shown the Shutting down screen. Nothing is lost: unsaved lines are
  saved next time. (The sleep / wake case and the 2-minute limit weren't reproduced here.)
- Small: voice takes come back when another take interrupts them; "RTX 3060 (12 GB)"; clip steadiness "go lower
  for a more monotone style"; Brain's heading says these settings go with the friend in an export.
- Seen, not changed: with nothing found, the guess is used whenever the Judge scores it 0.75+ (as in 2.7.8), also
  when you're not asking about the past; memory making after a reply can overlap a quick next turn (slower, no
  timeouts seen in "before the reply").

### v2.8.0 — Allow Background Running; the new starter Poppy; ready for GitHub (2026-10-27)
- Settings > App > Allow Background Running (off by default, works at once): on, your friend keeps listening and
  talking while FriendAlly is minimised or behind a movie, YouTube or a game; off, a hidden window sends silence
  (so a sentence still ends) and the trace says "WINDOW hidden or minimised: not listening". While hidden the lips
  aren't made (nobody sees them; the graphics card is left to the game). The window always opens with
  --disable-background-timer-throttling and --disable-renderer-backgrounding (hidden windows were slowed: late
  "hmm"s, the microphone's sound passed on late while a game takes the processor). Daydreams still only happen
  on screen. Tested here by simulating a hidden window (the browser pane blocks the microphone); the 4090 test
  is the real one. With speakers your friend hears the movie too: the hint says to use headphones.
- Starter Poppy: the owner's tuned Poppy (GitData zip, no memories): new emotion videos (Curious and Shy added;
  Bored, Grumpy, Nervous and Thinking gone), emotion volume 20%, Qwen3-TTS temperature 0.7, clone temperature
  0.9, 6 search words. Models stay the app's defaults (not pinned); the prompts were all the defaults, so the
  starter keeps none (later upgrades reach it). Idle.mp4 is unchanged, so the lip-sync cache stays valid.
- GitHub: README.md is now the project page (what FriendAlly is, the demo, Poppy / Julie / Sue, what you need,
  getting started, making your own companion, licence, third-party models are your responsibility, privacy). The
  old README is docs/User_Guide.md (the app's Help shows it). LICENSE: Apache 2.0 (MeYouTalk keeps its own).
  examples/Julie and examples/Sue: an example photo and idle video each; docs/media: their previews and the hero
  image (the demo's YouTube thumbnail, linking to it). GitData/ and Sue/ are ignored. GitHub gets one clean commit
  (no earlier history).

### v2.9.0 — MeYouTalk Video quality; Sue as a second starter; mouth packs travel with a friend (2026-11-29)
- MeYouTalk *Video* quality: the mouth is drawn from 37 short mouth-transition videos of the friend's own lips and
  jaw (MeYouTalk/VIDEO_MOUTHS.md), with crossfades where two sounds meet, motion blur on quick movements and a
  big blend that reaches the jaw and cheeks. Packs can be built from the videos (make_video_pack.py) and the still
  shapes taken from them (mids_from_videos.py).
- Shipped defaults are the owner's tuned settings: MeYouTalk with Video quality (a friend without a pack still
  uses MuseTalk, and the quality is capped to what the pack has), lip-sync batch 8, full screen, dark mode. Mouth
  looks for a new friend are the ones tuned by hand on Sue, without her placement (blend offset, mouth position):
  MeYouTalk a big soft oval (0.75 x 0.6, falloff 0.2 / 0.15), blur strength 15, blur edge 0.2; MuseTalk a narrow
  oval (width 0.36), mouth size 1.1, sharpen 1, saturation 1.14, brightness +10. Timing: MuseTalk -300 ms,
  MeYouTalk 0 ms.
- Starter Sue next to Poppy: Poppy shows emotion videos, Sue shows Video quality (no emotion videos; her idle
  video carries its ComfyUI workflow). Both arrive on the first start; Poppy greets. Starter Poppy keeps the
  automatic MeYouTalk blend (her picture pack shows her first frame outside the mouth: a light patch on her nose
  with the big blend).
- Sharing: a friend file now holds the MeYouTalk mouth pack made for their idle video (calibration, pictures,
  mouth videos; not the pack's work files) and their MeYouTalk mouth look (it was left out before). Import has a
  new part, **Idle video & mouth**: only the idle video, its looks and the pack, keeping the emotion videos,
  emotions and memories. *Emotions & videos* brings the pack too.
- Full screen: captions beside the video hold the whole reply in smaller text; links and tooltips no longer pop
  up separate windows over the full-screen video. MuseTalk steps its mouth frame rate down (20 / 15 / 12) when
  the card can't keep up, instead of stopping a few seconds into a reply.
- Start fresh's message names the friend's own data\old_<date> folder.

### v2.9.1 — a mouth pack on a new idle video; Contents; the emotion after talking (2026-11-30)
- A mouth pack is no longer lost when the idle video changes (same face, another file: it was tied to the file's
  SHA-256). Settings shows *placed on another idle video*, starts the dots where the mouth was, and *Use this
  mouth pack here* (or Update lip-sync) re-places it in seconds. Each idle video's placement is kept
  (`avatar-calibration.for-<sha>.json` beside the current one), so switching back finds it; exports carry the
  placement for the idle video in use.
- **Mouth pack to use**: any friend's pack, or one that comes with MeYouTalk, can be placed on this friend (a copy;
  their own pack is kept as `lipsync-library.old-<time>`; the blend starts on Automatic). Tried: Sue's video mouths
  on Poppy's idle work at Video quality (renders/poppy_with_sue_mouths.jpg), best with the Automatic blend.
- Settings → **Contents** in the header: every section and box; a click opens it (and the boxes it sits in) and
  scrolls to it. Open boxes are remembered on this computer.
- Emotions → **After talking, show how they feel**: the current emotion's video plays once after a reply, then
  idle; listening, thinking or talking end it as usual. Per friend (`emotion_after_talk`), on for starter Poppy.

### v2.9.2 — a mouth pack from your own mouth videos (2026-12-01)
- `examples/Mouth videos/`: the two ComfyUI workflows (inside the videos) and all prompts Sue's 37 mouth videos were
  made with, and the steps. The README shows Sue talking (`docs/media/sue-talking.gif`).
- Put the 37 mouth videos in `characters\<friend>\MeYouTalk Video\` (Settings: *Open their MeYouTalk Video
  folder*): *Mouth pack to use* offers *Their own mouth videos (n of 37)*, and *Make the pack from these videos*
  (or Update lip-sync) builds the pack in under a minute: `make_video_pack.py` without pictures (the 13 stills
  from the videos' frames, `STILL_FRAMES`), placed at the dots, then `mids_from_videos.py --full` (all 23 shapes
  from the recordings). The videos move into the pack; any earlier pack is kept (`.old-<time>`). Missing videos
  are listed first; the 13 the stills need must be there (a clear error otherwise, nothing changed).
- *Save their face for mouth videos*: the idle video's first frame cropped to the base framing (512 x 512, lips
  level, centre 257,248, 154 px wide) from the dots: `characters\<friend>\mouth-video-face.png`, the start
  picture for making the videos.
- The emotion video played once after talking now has its sound (if *Play the emotion videos' sound* is on);
  it was muted, as the sound only played while listening.
- Thinking sounds (and speech): the idle frame each mouth chunk is drawn on is the one on screen when its mouth
  frames are SEEN (the sound's start + lip offset + the sound output's delay), not the sound's start. The mouth
  layer is a whole picture of that frame, so the gap showed as ghosted eyes and doubled blinks as it faded in and
  out, worst on the short thinking sounds and on speakers / a TV with a bigger delay. Measured here: 2-3 frames
  behind before, about 0-1 after.
- A reply that reaches *Max reply tokens* stops mid-sentence: that unfinished last sentence is no longer said
  (it sounded like the voice being cut off); `stream_chat(info=)` reports Ollama's done_reason "length".
- Barge-in fades the voice out over 150 ms (was 50 ms).
- Mouth videos of another size than 512 x 512 (the same framing) are scaled to it when they load.
- Docs: User Guide *Your own mouth videos*, `examples/Mouth videos/README.md` (the example video with its
  ComfyUI workflow), README step 5, VIDEO_MOUTHS.md.
