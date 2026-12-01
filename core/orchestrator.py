"""The creature's heart: turn-taking, state machine, barge-in and the speaking pipeline.

States: IDLE, LISTENING, THINKING, SPEAKING, INTERRUPTED, SLEEPING.
Every async job belongs to a turn_id; results from an old turn are dropped.
"""
import asyncio
import base64
import logging
import os
import random
import re
import time
from collections import deque

import numpy as np

from adapters.tts import SAMPLE_RATE as TTS_RATE
from adapters.vad import FRAME, FRAME_MS
from core import pipeline, situation
from core.conversation import _hours_since, relative_age
from core.forgetting_window import may_update_about_you, process_evicted, read_about_you, update_about_you
from core.sleep import sleep_maintenance
from core.subconscious import emotion_text
from core.trace import REDACTED, TRACE, current_turn

log = logging.getLogger("orchestrator")

SENTENCE_END = re.compile(r"(?<=[.!?…])[\"')\]]*\s+")
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
JUNK = {"", "you", "you.", "thank you.", "thanks for watching!", ".", "bye.", "uh", "um", "hmm"}
DEBUG_VAD = bool(os.environ.get("FRIENDALLY_DEBUG_VAD"))
PRE_ROLL = 12                                    # frames (~380 ms) kept before speech onset


MARKDOWN = re.compile(r"[*_`]")


def clean_for_speech(text):
    """What the voice is given: the reply without emoji (read out by name: "smiling face with smiling eyes") and
    without Markdown marks (*, _, `), keeping the words inside them: "*The Network*" is read as "The Network" (it
    was dropped as a stage direction). Everything else is left to the voice: Kokoro and Qwen3-TTS both say %, $,
    degrees, &, @, #1, dashes, ellipses and quotes correctly (tests/tts_symbols.py), and the brain writes no stage
    directions (tests/symbol_eval.py), so an aside in brackets is something she says."""
    text = MARKDOWN.sub(" ", EMOJI.sub(" ", text))
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)       # "*The Network*?" -> "The Network?", not "Network ?"
    return re.sub(r"\s+", " ", text).strip()


def speakable(text):
    """Something a voice can say: at least one letter after stage directions and symbols are removed (a "sentence"
    like "..." or "—" made the voice run on in near-silence)."""
    return bool(re.search(r"[^\W\d_]", clean_for_speech(text)))


async def without_thinking(stream):
    """Drop <think>...</think> reasoning from a reply stream (some models, e.g. DeepSeek-R1 variants, write it into
    the reply even when thinking is off); a stray </think> drops what came before it."""
    buf, inside = "", False
    async for piece in stream:
        buf += piece
        out = ""
        while True:
            if inside:
                j = buf.find("</think>")
                if j < 0:
                    buf = buf[-8:]
                    break
                buf, inside = buf[j + 8:], False
                continue
            i, j = buf.find("<think>"), buf.find("</think>")
            if j >= 0 and (i < 0 or j < i):
                out, buf = "", buf[j + 8:]
                continue
            if i >= 0:
                out += buf[:i]
                buf, inside = buf[i + 7:], True
                continue
            k = buf.rfind("<")
            if k >= 0 and ("<think>".startswith(buf[k:]) or "</think>".startswith(buf[k:])):
                out, buf = out + buf[:k], buf[k:]            # maybe the start of a tag: wait for more
            else:
                out, buf = out + buf, ""
            break
        if out:
            yield out
    if buf and not inside:
        yield buf


def first_person(text, name):
    """Small models sometimes talk about themselves by name ("Mog is so proud of you"). Fix the common,
    grammar-safe forms; anything else is left alone."""
    n = re.escape(name)
    for pat, rep in ((rf"\b{n} is\b", "I'm"), (rf"\b{n} was\b", "I was"), (rf"\b{n} has\b", "I have"),
                     (rf"\b{n} will\b", "I'll"), (rf"\b{n} can\b", "I can"), (rf"\b{n} would\b", "I'd"),
                     (rf"\b{n}'s\b", "my"), (rf"\b{n} and I\b", "I")):
        text = re.sub(pat, rep, text)
        text = re.sub(pat.replace(r"\b" + n, r"\b" + n.lower()), rep, text)
    return text[:1].upper() + text[1:] if text else text


class Orchestrator:
    def __init__(self, app_state):
        self.a = app_state                       # cfg, models, memory, convo, state, subconscious
        self.state = "IDLE"
        self.turn_id = 0
        self.greeted = False                       # she says hello once per start, when the window is listening
        self.closing = False                       # FriendAlly is shutting down: hear nothing, say nothing
        self.ws = None
        self.turn_tasks = set()
        self.partial_task = None
        self.sleep_task = None
        self.mem_lock = asyncio.Lock()            # window processing and sleep never overlap
        self.last_activity = time.monotonic()
        self.window_visible = False              # the main window is on screen (not minimised, not Settings)
        self.can_hear = False                    # ... and its microphone is listening
        self.daydreaming = False
        self.typing_at = 0.0                     # last time the user typed (they're reading along: no sleep)
        self.typing_text = ""
        self.sleep_tick = 0.0                    # while asleep, the sleep timer keeps ticking (daydream chances)
        self.turn_audio = []                     # frames of the utterance being answered
        self.carry_frames = []                   # user kept talking before we replied: merge turns
        self.spoke_this_turn = False
        self.reply_so_far = ""
        self.reply_logged = False
        self._reset_audio()

    # ---- plumbing --------------------------------------------------------------
    @property
    def cfg(self):
        return self.a.cfg

    def _reset_audio(self):
        self.pending = np.zeros(0, np.int16)
        self.pre_roll = deque(maxlen=PRE_ROLL)
        self.in_speech = False
        self.speech_run_ms = 0
        self.silence_ms = 0
        self.utterance = []

    async def send(self, msg):
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send_json(msg)
        except Exception:
            pass

    async def send_bytes(self, data: bytes):
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send_bytes(data)
        except Exception:
            pass

    async def set_state(self, s):
        mood = emotion_text(self.a.subconscious.emotion) if self.a.subconscious else ""   # no friend: no mood
        if s != self.state:
            log.info("state %s -> %s", self.state, s)
            TRACE("STATE", f"{self.state} -> {s}", emotion=mood)
        self.state = s
        await self.send({"type": "state", "state": s, "turn_id": self.turn_id, "emotion": mood})

    def _spawn(self, coro, turn=True):
        t = asyncio.create_task(coro)
        if turn:
            self.turn_tasks.add(t)
            t.add_done_callback(self.turn_tasks.discard)
        t.add_done_callback(self._log_task_error)
        return t

    @staticmethod
    def _log_task_error(t):
        if not t.cancelled() and t.exception():
            log.error("task failed", exc_info=t.exception())

    async def attach(self, ws):
        """The newest window is the one we listen and talk to; older ones are ignored."""
        self.clients = [c for c in getattr(self, "clients", []) if c is not ws] + [ws]
        self.ws = ws
        self.window_visible, self.can_hear = True, False      # it says when its microphone listens
        self._reset_audio()
        self.a.vad.reset()
        await self.set_state(self.state)

    def detach(self, ws):
        self.clients = [c for c in getattr(self, "clients", []) if c is not ws]
        if self.ws is ws:
            self.ws = self.clients[-1] if self.clients else None     # fall back to an older open window
            self.window_visible = self.can_hear = False
            self._reset_audio()
            self.a.vad.reset()

    # ---- microphone audio ------------------------------------------------------
    async def on_audio(self, data: bytes):
        if self.a.char_id is None or self.a.stt is None or self.closing:   # no friend / hearing off / closing
            return
        self.pending = np.concatenate([self.pending, np.frombuffer(data, np.int16)])
        conv = self.cfg["conversation"]
        thr = float(self.cfg["vad"]["threshold"])
        while len(self.pending) >= FRAME:
            frame, self.pending = self.pending[:FRAME], self.pending[FRAME:]
            p = self.a.vad.prob(frame)
            if DEBUG_VAD:
                self._dbg = getattr(self, "_dbg", []) + [p]
                if len(self._dbg) >= 60:
                    TRACE("VAD-DEBUG", f"max {max(self._dbg):.2f} mean {sum(self._dbg) / 60:.2f} "
                                       f"level {int(np.abs(frame).max())} in_speech={self.in_speech}")
                    self._dbg = []
            if not self.in_speech:
                self.pre_roll.append(frame)
                if p >= thr:
                    self.speech_run_ms += FRAME_MS
                elif p < thr - 0.15:
                    self.speech_run_ms = 0
                if self.speech_run_ms >= int(conv["min_speech_ms"]):
                    self.in_speech, self.silence_ms = True, 0
                    self.utterance = list(self.pre_roll)
                    await self.on_speech_start()
            else:
                self.utterance.append(frame)
                self.silence_ms = 0 if p >= thr - 0.15 else self.silence_ms + FRAME_MS
                if self.silence_ms >= int(conv["silence_endpoint_ms"]):
                    self.in_speech, self.speech_run_ms = False, 0
                    frames, self.utterance = self.utterance, []
                    self.pre_roll = deque(maxlen=PRE_ROLL)
                    await self.on_speech_end(frames)

    @staticmethod
    def _f32(frames):
        return np.concatenate(frames).astype(np.float32) / 32768.0

    # ---- turn-taking -------------------------------------------------------------
    async def on_speech_start(self):
        self.last_activity = time.monotonic()
        TRACE("VAD", f"speech started (while {self.state})")
        if self.state in ("THINKING", "SPEAKING"):
            await self.interrupt()
        elif self.state == "SLEEPING":
            self._stop_sleep_work()
        current_turn.set(self.turn_id + 1)          # label everything heard as the coming turn
        if self.carry_frames:
            TRACE("TURN-MERGE", "user resumed before any reply: previous audio carried into this turn")
            self.utterance = self.carry_frames + self.utterance
            self.carry_frames = []
        self.a.subconscious.reset_utterance()
        await self.set_state("LISTENING")
        self.partial_task = self._spawn(self._partial_loop(), turn=False)

    async def on_typing(self, text):
        """The user is typing: listening (waking up if asleep), the live emotion follows what they've typed so far
        (and so the emotion videos), and no falling asleep. Sending it (Enter) starts the reply as usual."""
        text = text.strip()
        self.last_activity = time.monotonic()
        if not text:                               # cleared the box: back to idle
            if self.typing_at and self.state == "LISTENING" and not self.in_speech:
                await self.set_state("IDLE")
            self.typing_at, self.typing_text = 0.0, ""
            return
        if self.in_speech or self.state not in ("IDLE", "SLEEPING", "LISTENING"):
            return                                  # talking, or she's thinking / speaking: leave it
        if self.state == "SLEEPING":
            self._stop_sleep_work()
        if not self.typing_at:
            self.a.subconscious.reset_utterance()
        self.typing_at, self.typing_text = time.monotonic(), text
        if self.state != "LISTENING":
            await self.set_state("LISTENING")
        # the emotion is checked at most every 1.5 s while typing (steadier, and less work for the graphics card);
        # words that arrive in between are checked once the 1.5 s are up
        wait = 1.5 - (time.monotonic() - getattr(self, "typing_checked", 0))
        if wait <= 0 and not self.a.subconscious.busy:
            self.typing_checked = time.monotonic()
            self._spawn(self._subconscious_pass(text), turn=False)
        elif not getattr(self, "typing_later", None) or self.typing_later.done():
            self.typing_later = self._spawn(self._typing_check_later(max(wait, 0.3)), turn=False)

    async def _typing_check_later(self, wait):
        await asyncio.sleep(wait)
        if self.typing_at and self.typing_text and self.state == "LISTENING" and not self.a.subconscious.busy:
            self.typing_checked = time.monotonic()
            await self._subconscious_pass(self.typing_text)

    async def interrupt(self):
        """Barge-in: invalidate the current turn; nothing from it may come back."""
        TRACE("BARGE-IN", f"user spoke during {self.state}: turn {self.turn_id} invalidated"
                          + (", partly spoken reply dropped" if self.spoke_this_turn else ""),
              dropped=self.reply_so_far if self.spoke_this_turn else "")
        self.turn_id += 1
        for t in list(self.turn_tasks):
            t.cancel()
        await self.a.lipsync.cancel(self.turn_id - 1)     # stop drawing the old mouth frames
        await self.send({"type": "interrupt", "turn_id": self.turn_id})
        await self.set_state("INTERRUPTED")
        if self.spoke_this_turn and not self.reply_logged:
            self.a.convo.append("assistant", self.reply_so_far, interrupted=True)
        else:
            self.carry_frames = self.turn_audio   # they hadn't finished: answer both parts together
        self.turn_audio = []
        self.spoke_this_turn, self.reply_so_far = False, ""

    async def _partial_loop(self):
        interval = int(self.cfg["stt"].get("partial_interval_ms", 500)) / 1000
        sub_interval = int(self.cfg["subconscious"].get("update_interval_ms", 500)) / 1000
        last_len, last_sub = 0, 0.0
        loop = asyncio.get_running_loop()
        while self.in_speech:
            await asyncio.sleep(interval)
            frames = list(self.utterance)
            if not self.in_speech or len(frames) - last_len < 6:     # debounce: ~200 ms new audio
                continue
            last_len = len(frames)
            t0 = time.perf_counter()
            text = await loop.run_in_executor(None, self.a.stt.transcribe, self._f32(frames))
            TRACE("STT-PARTIAL", f"{len(frames) * FRAME_MS / 1000:.1f}s audio -> "
                                 f"{(time.perf_counter() - t0) * 1000:.0f} ms", text=text)
            if not self.in_speech:
                break
            await self.send({"type": "partial", "text": text})
            if time.monotonic() - last_sub >= sub_interval and not self.a.subconscious.busy:
                last_sub = time.monotonic()
                self._spawn(self._subconscious_pass(text), turn=False)

    async def _subconscious_pass(self, text):
        await self.a.subconscious.update(text, self.a.convo.recent(6))
        s = self.a.subconscious
        await self.send({"type": "subconscious", "emotion": emotion_text(s.proposed), "category": s.category,
                         "candidates": [c["memory"] for c in s.candidates], "scores": s.scores,
                         "recalled": [m["memory"] for m in s.recalled], "ms": s.last_ms})

    async def on_speech_end(self, frames):
        TRACE("VAD", f"speech ended after {self.cfg['conversation']['silence_endpoint_ms']} ms silence "
                     f"({len(frames) * FRAME_MS / 1000:.1f}s utterance)")
        if self.partial_task:
            self.partial_task.cancel()
        tid = await self._begin_turn()
        self.turn_audio = frames
        self._spawn(self._respond_audio(tid, self._f32(frames)))

    async def _begin_turn(self, filler=True):
        self.turn_id += 1
        current_turn.set(self.turn_id)
        self.spoke_this_turn, self.reply_so_far, self.reply_logged = False, "", False
        await self.set_state("THINKING")
        if filler:
            TRACE("FILLER", "thinking sound requested from the browser")
        await self.send({"type": "thinking", "turn_id": self.turn_id, "filler": filler})  # browser plays a filler
        return self.turn_id

    async def _respond_audio(self, tid, audio):
        t_end = time.perf_counter()
        text = await asyncio.get_running_loop().run_in_executor(None, self.a.stt.transcribe, audio)
        log.info("turn %d heard (%.0f ms): %s", tid, (time.perf_counter() - t_end) * 1000, REDACTED)
        TRACE("STT-FINAL", f"{len(audio) / 16000:.1f}s audio -> {(time.perf_counter() - t_end) * 1000:.0f} ms",
              text=text)
        if tid != self.turn_id:
            return
        if text.strip().lower() in JUNK:
            TRACE("TURN", "ignored (noise / junk transcript)", text=text)
            self.turn_audio = []
            await self.send({"type": "cancel", "turn_id": tid})
            await self.set_state("IDLE")
            return
        await self._reply(tid, text, t_end)

    async def _reply(self, tid, text, t_end):
        await self.send({"type": "user_text", "text": text, "turn_id": tid})
        recent = self.a.convo.recent(int(self.cfg["conversation"]["recent_turns"]))
        emotion, recalled = await self.a.subconscious.finalize(text, recent)
        if tid != self.turn_id:
            return
        past = situation.text(self.a.state)
        await self.send({"type": "context", "emotion": emotion_text(emotion),
                         "memories": [("(imagined) " if m.get("guess") else "") + m["memory"] for m in recalled]})
        new_friend = not past and self.a.memory.count() == 0 and len(recent) < 20
        v = self.reply_values(text, recent, emotion, recalled, past, new_friend)
        # getting to know you: at most every 4th reply while About the User is nearly empty (every reply was pushy)
        self.since_asked = getattr(self, "since_asked", 3) + 1
        if not v["about_you"].strip() and self.since_asked >= 4:      # only while About the User is empty
            v["getting_to_know"], self.since_asked = True, 0
        pipeline.remember_values("reply", v)
        messages = pipeline.render("reply", v)
        used = [m["id"] for m in pipeline.memories_used("reply", v) if m.get("id")]
        self.a.memory.refresh(used)                 # 'last recalled': only what reached the reply
        if used:
            TRACE("MEMORY-RECALLED", f"{len(used)} memory(ies) reached the reply: last recalled now", ids=used)
        TRACE("CONTEXT", f"emotion={emotion_text(emotion)}, {len(recalled)} memories"
                         f"{' (a guess)' if any(m.get('guess') for m in recalled) else ''}, {len(recent)} recent lines, "
                         f"situation: {len(past.splitlines())} part(s), asks to remember: {self.a.subconscious.about_past}")
        await self._say(tid, messages, emotion, text, t_end)

    def reply_values(self, text, recent, emotion, recalled, past, new_friend, left_off=""):
        """The information the Reply and Greeting steps can use (see pipeline.live_value)."""
        gap = _hours_since(recent[-1]["timestamp"]) if recent else 0
        ago = relative_age(recent[-1]["timestamp"]) if recent else ""
        return {"name": self.cfg["character"]["name"], "said": text or "", "recent": list(recent),
                "emotion": emotion_text(emotion), "memories": list(recalled), "asks": self.a.subconscious.about_past,
                "situation": past, "time_since": ago if gap >= 2 else "", "just_met": new_friend,
                "came_back": ago if recent and not new_friend else "",
                "left_off": left_off or "see the conversation above.", "ago": ago,
                "identity": self.a.identity().strip(), "about_you": self.a.about_you(),
                "max_sentences": self.cfg["conversation"]["maximum_sentences"]}

    async def _say(self, tid, messages, emotion, user_text, t_end, **log_extra):
        """Stream the reply sentence by sentence into the voice (and lips); log it once it has been said.
        user_text None = she speaks first (a greeting): no user line is logged."""
        sentences = asyncio.Queue()
        speaker = self._spawn(self._speak(tid, user_text, sentences, t_end, emotion_text(emotion)))
        llm_cfg, conv = self.cfg["llm"], self.cfg["conversation"]
        max_s = int(conv["maximum_sentences"])
        buf, count, full = "", 0, ""
        t_llm = time.perf_counter()
        info = {}
        stream = self.a.llm.stream_chat(llm_cfg["model"], messages, int(conv["max_reply_tokens"]),
                                        float(llm_cfg.get("temperature", 0.8)), think=llm_cfg.get("think", False),
                                        purpose="LLM-GREETING" if log_extra.get("greeting") else
                                        "LLM-DAYDREAM" if log_extra.get("daydream") else "LLM-REPLY", info=info)
        try:
            async for piece in without_thinking(stream):
                if tid != self.turn_id:
                    return
                buf += piece
                parts = SENTENCE_END.split(buf)
                for s in parts[:-1]:
                    s = first_person(s, self.cfg["character"]["name"])
                    if count < max_s and speakable(s):
                        await sentences.put(s.strip())
                        full += s.strip() + " "
                        count += 1
                buf = parts[-1]
                if count >= max_s:
                    break
            buf = first_person(buf, self.cfg["character"]["name"])
            if info.get("cut") and count and buf.strip():
                # the reply ran into Max reply tokens: it stops mid-sentence, and saying that half sentence sounds
                # like the voice being cut off. End on the last whole sentence instead.
                TRACE("REPLY", f"Max reply tokens reached: the unfinished last sentence isn't said ({len(buf.split())} words)")
                buf = ""
            if buf.strip() and count < max_s and speakable(buf):
                await sentences.put(buf.strip())
                full += buf.strip()
        finally:
            await stream.aclose()                  # closing the request stops Ollama generating
            await sentences.put(None)
        log.info("turn %d llm %.0f ms: %s", tid, (time.perf_counter() - t_llm) * 1000, REDACTED)
        await speaker
        if tid == self.turn_id and full.strip():
            self.a.convo.append("assistant", full.strip(), emotion=emotion_text(emotion), **log_extra)
            self.reply_logged = True             # an interruption during the last words won't log it twice

    async def _speak(self, tid, user_text, sentences, t_end, emotion_label=None):
        if self.a.tts is None and self.cfg["tts"].get("backend") == "none":
            await self._caption_only(tid, user_text, sentences, t_end)
            return
        loop = asyncio.get_running_loop()
        seq, sentence_no = 0, -1
        tts = self.a.tts
        while True:
            s = await sentences.get()
            if s is None or tid != self.turn_id:
                break
            if tts is None:                        # voice unloaded (the video studio is using the GPU)
                TRACE("TTS", "no voice loaded right now (video studio busy)")
                break
            spoken = clean_for_speech(s)
            sentence_no, part = sentence_no + 1, 0
            chunks = asyncio.Queue()

            def produce():                         # runs in a worker thread; streams audio chunks
                try:
                    for a in tts.stream(spoken, emotion_label, should_stop=lambda: tid != self.turn_id):
                        loop.call_soon_threadsafe(chunks.put_nowait, a)
                except Exception as e:            # surface TTS errors in the trace/log
                    loop.call_soon_threadsafe(chunks.put_nowait, e)
                finally:
                    loop.call_soon_threadsafe(chunks.put_nowait, None)

            t0 = time.perf_counter()
            worker = loop.run_in_executor(None, produce)
            first_ms, dur, sentence_start, failed = None, 0.0, True, None
            # MeYouTalk times the mouth from the words: it needs each sentence as ONE clip with exactly its words
            # (MuseTalk takes the pieces as they come)
            whole = self.a.lipsync.ready and bool((self.a.lipsync.info or {}).get("complete_audio_chunks"))
            pieces = []

            async def emit(audio):
                nonlocal seq, part, sentence_start
                if seq == 0:
                    # From here the user's line is committed (it can no longer merge with a follow-up).
                    if user_text is not None:
                        self.a.convo.append("user", user_text)
                    self.turn_audio = []
                    self.spoke_this_turn = True
                    await self.set_state("SPEAKING")
                    log.info("turn %d first audio %.0f ms after end of speech", tid,
                             (time.perf_counter() - t_end) * 1000)
                    TRACE("LATENCY", f"first reply audio sent {(time.perf_counter() - t_end) * 1000:.0f} ms after "
                                     f"the turn ended" + (" (whole sentence, for the lips)" if whole else ""))
                if sentence_start:
                    self.reply_so_far = (self.reply_so_far + " " + s).strip()
                pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()
                msg = {"type": "audio", "turn_id": tid, "seq": seq, "sample_rate": TTS_RATE,
                       "pcm": base64.b64encode(pcm).decode()}
                # the browser will ask for its mouth frames; the lips get the exact words being spoken too
                words = {"text": spoken, "sentence": sentence_no, "part": part}
                if whole:
                    words["text_scope"] = "audio"      # these words are all and only this clip's
                self.a.lipsync.keep_audio(tid, seq, TTS_RATE, pcm, words)
                part += 1
                if sentence_start:
                    msg["text"] = s                # caption once per sentence
                await self.send(msg)
                seq += 1
                sentence_start = False

            while True:
                audio = await chunks.get()
                if audio is None:
                    break
                if isinstance(audio, Exception):
                    failed = audio
                    continue
                if tid != self.turn_id:
                    continue                       # interrupted: drop whatever is still coming
                first_ms = first_ms or (time.perf_counter() - t0) * 1000
                dur += len(audio) / TTS_RATE
                if whole:
                    pieces.append(audio)
                else:
                    await emit(audio)
            if whole and pieces and failed is None and tid == self.turn_id:
                await emit(np.concatenate(pieces))  # a failed or interrupted sentence is dropped, never sent half
            await worker
            if failed is not None:
                # The voice failed (seen: graphics memory full). Before, the error ended the turn half way: the
                # window said "talking" with nothing said. Now the rest of the reply is shown as captions.
                log.warning("the voice failed, showing the reply as captions: %s", failed)
                TRACE("TTS", f"FAILED ({type(failed).__name__}): {failed} - the rest of the reply is shown as captions")
                try:
                    import torch
                    torch.cuda.empty_cache()
                except Exception:
                    pass
                if seq == 0 and user_text is not None:
                    self.a.convo.append("user", user_text)
                rest = [s]
                while (more := await sentences.get()) is not None:
                    rest.append(more)
                for r in rest:
                    if tid == self.turn_id:
                        self.reply_so_far = (self.reply_so_far + " " + r).strip()
                        await self.send({"type": "caption", "turn_id": tid, "text": r})
                if tid == self.turn_id and seq == 0:
                    self.spoke_this_turn = False
                    self.last_activity = time.monotonic()
                    await self.set_state("IDLE")
                    self._spawn(self._window_work(), turn=False)
                elif tid == self.turn_id:
                    await self.send({"type": "audio_end", "turn_id": tid, "chunks": seq})
                return
            TRACE("TTS", f"{type(tts).__name__}: {dur:.2f}s audio, first chunk {first_ms or 0:.0f} ms, total "
                         f"{(time.perf_counter() - t0) * 1000:.0f} ms" + ("" if tid == self.turn_id else " (interrupted)"),
                  text_to_tts=spoken, voice_instruction=getattr(tts, "instruct", lambda e: "(kokoro: none)")(emotion_label))
            if tid != self.turn_id:
                return
        if tid == self.turn_id:
            if seq == 0:
                await self.send({"type": "cancel", "turn_id": tid})
                await self.set_state("IDLE")
            else:
                await self.send({"type": "audio_end", "turn_id": tid, "chunks": seq})

    async def _caption_only(self, tid, user_text, sentences, t_end):
        """Voice engine "None": the reply appears as captions, sentence by sentence; nothing is spoken."""
        started = False
        while True:
            s = await sentences.get()
            if s is None or tid != self.turn_id:
                break
            if not started:
                started = True
                if user_text is not None:
                    self.a.convo.append("user", user_text)
                self.turn_audio = []
                self.spoke_this_turn = True
                await self.set_state("SPEAKING")
                TRACE("LATENCY", f"first reply text sent {(time.perf_counter() - t_end) * 1000:.0f} ms after the turn "
                                 f"ended (no voice: captions only)")
            self.reply_so_far = (self.reply_so_far + " " + s).strip()
            await self.send({"type": "caption", "turn_id": tid, "text": s})
        if tid != self.turn_id:
            return
        if not started:
            await self.send({"type": "cancel", "turn_id": tid})
            await self.set_state("IDLE")
            return
        self.spoke_this_turn = False
        self.last_activity = time.monotonic()
        await self.set_state("IDLE")
        self._spawn(self._window_work(), turn=False)

    async def on_client_message(self, msg):
        kind = msg.get("type")
        if (self.a.char_id is None or self.closing) and kind != "log":
            return
        if kind == "playback_done":
            if msg.get("turn_id") == self.turn_id and self.state == "SPEAKING":
                self.last_activity = time.monotonic()
                self.spoke_this_turn = False
                await self.set_state("IDLE")
                self._spawn(self._window_work(), turn=False)   # she just stopped speaking
        elif kind == "typing":                     # typing (not sent yet): react as if they were saying it
            await self.on_typing(str(msg.get("text", "")))
        elif kind == "text":                       # typed message: same path, minus STT
            text = msg.get("text", "").strip()
            self.typing_at, self.typing_text = 0.0, ""
            if text:
                TRACE("TYPED", f"{len(text)} characters", text=text)
                if self.state in ("THINKING", "SPEAKING"):
                    await self.interrupt()
                    self.carry_frames = []
                if self.state == "SLEEPING":
                    self._stop_sleep_work()
                self.last_activity = time.monotonic()
                self.a.subconscious.reset_utterance()
                tid = await self._begin_turn()
                self._spawn(self._reply(tid, text, time.perf_counter()))
        elif kind == "lip_request":                 # browser: this chunk starts on idle frame N
            if msg.get("turn_id") == self.turn_id:
                await self.a.lipsync.speak(msg["turn_id"], msg["seq"], msg["start_frame"])
        elif kind == "lip_filler":                 # a thinking sound is about to play: give it a mouth too
            if msg.get("turn_id") == self.turn_id and self.a.filler_pcm:
                pcm = self.a.filler_pcm(msg.get("filler", ""))
                if pcm:
                    await self.a.lipsync.speak_pcm(msg["turn_id"], msg["seq"], msg["start_frame"], *pcm,
                                                   words={"text": msg.get("filler", ""), "sentence": -1, "part": 0,
                                                          "text_scope": "audio"})
        elif kind == "log":                        # browser-side events (what was actually played)
            TRACE("BROWSER", f"{msg.get('event')}: {msg.get('detail', '')}")
            if msg.get("event") == "MIC" and str(msg.get("detail", "")).startswith("listening"):
                self.can_hear = True
                self._spawn(self.greet(), turn=False)          # the window is open and can hear: say hello
            elif msg.get("event") == "MIC" and str(msg.get("detail", "")).startswith("ERROR"):
                self._spawn(self.greet(), turn=False)          # no microphone: still say hello (you can type)
        elif kind == "visibility":                 # the window was minimised / hidden, or is back on screen
            self.window_visible = bool(msg.get("visible"))
            hears = self.window_visible or (self.cfg.get("app") or {}).get("background")
            TRACE("WINDOW", ("on screen" if self.window_visible else "hidden or minimised") +
                  ("" if hears else ": not listening (Allow Background Running is off)"))
        elif kind == "sleep_now":
            self.last_activity = 0

    # ---- she speaks first ------------------------------------------------------------
    async def greet(self):
        """Once per start, when the window is listening: she has just 'come back' and says the most natural
        thing, knowing how long it has been and where the last conversation left off."""
        if self.greeted or self.closing or self.a.char_id is None or not self.cfg["conversation"].get("greet_on_start", True):
            return
        self.greeted = True
        await asyncio.sleep(1.5)                   # let the window settle (and give the user first word)
        if self.state not in ("IDLE", "SLEEPING") or self.in_speech:
            TRACE("GREETING", f"skipped: {self.state}")
            return
        self._stop_sleep_work()
        self.last_activity = time.monotonic()
        tid = await self._begin_turn(filler=False)
        # earlier hellos aren't conversation: shown them, the model repeated its last greeting word for word
        recent = [r for r in self.a.convo.recent(int(self.cfg["conversation"]["recent_turns"])) if not r.get("greeting")]
        past = situation.text(self.a.state)
        new_friend = not past and self.a.memory.count() == 0 and len(recent) < 20
        uses = any(e.get("key") == "left_off" and e.get("on") is not False
                   for e in pipeline.ACTIVE.current()["steps"].get("greeting") or [])
        left_off = "" if new_friend or not recent or not uses else await self._left_off(recent)
        if tid != self.turn_id:
            return
        emotion = self.a.subconscious.emotion
        v = self.reply_values("", recent, emotion, [], past, new_friend, left_off)
        pipeline.remember_values("greeting", v)
        messages = pipeline.render("greeting", v)
        TRACE("GREETING", f"your friend speaks first ({'first meeting' if new_friend else 'coming back'})",
              request=messages[-1]["content"] if messages else "")
        await self._say(tid, messages, emotion, None, time.perf_counter(), greeting=True)

    async def _left_off(self, recent):
        """One or two sentences, from her point of view, on where the last conversation ended."""
        v = {"name": self.cfg["character"]["name"], "recent": list(recent), "about_you": self.a.about_you()}
        pipeline.remember_values("left_off", v)
        try:
            out = await self.a.llm.json_chat(self.cfg["subconscious"]["model"], pipeline.render("left_off", v),
                                             pipeline.answer_schema("left_off", self.cfg), temperature=0.2, max_tokens=120, purpose="GREETING-LEFT-OFF")
            return " ".join(str(out.get("left_off", "")).split()[:60])
        except Exception as e:
            log.warning("could not summarise where we left off: %s", e)
            return ""

    # ---- idle / sleep ------------------------------------------------------------------
    async def run_background(self):
        while True:
            await asyncio.sleep(1)
            if self.a.char_id is None or self.closing:
                continue
            idle_for = time.monotonic() - self.last_activity
            after = float(self.cfg["conversation"]["sleep_after_seconds"])
            if self.daydreaming:
                continue
            if self.state in ("IDLE", "INTERRUPTED") and not self.in_speech and idle_for >= after:
                if self._daydream_dice():
                    self.last_activity = time.monotonic()
                    self._spawn(self.daydream(asleep=False), turn=False)
                else:
                    await self._fall_asleep()
            elif self.state == "SLEEPING" and time.monotonic() - self.sleep_tick >= after:
                self.sleep_tick = time.monotonic()            # asleep, the timer keeps ticking
                if self._daydream_dice():
                    self._spawn(self.daydream(asleep=True), turn=False)
            elif self.typing_at and time.monotonic() - self.typing_at > 60 and not self.in_speech:
                # safety net: the window returns them to idle when their emotion video ends after typing stops
                self.typing_at, self.typing_text = 0.0, ""
                if self.state == "LISTENING":
                    await self.set_state("IDLE")
            elif self.state == "INTERRUPTED" and not self.in_speech and idle_for > 3:
                self.carry_frames = []
                await self.set_state("IDLE")

    async def _fall_asleep(self):
        await self.set_state("SLEEPING")
        self.sleep_tick = time.monotonic()
        self.sleep_task = self._spawn(self._sleep_work(), turn=False)

    # ---- daydreaming: a curious question, out loud, only while the window is there and can hear -------------
    def _daydream_dice(self):
        d = self.cfg.get("daydream") or {}
        if not d.get("enabled") or self.ws is None or not self.window_visible:     # on screen (mic or typing)
            return False
        roll = random.random()
        hit = roll < float(d.get("chance", 0.1))
        TRACE("DAYDREAM", f"the sleep timer ticked ({'asleep' if self.state == 'SLEEPING' else 'awake'}): "
                          f"{'daydreaming' if hit else 'no daydream'} (rolled {roll:.2f}, chance {d.get('chance', 0.1)})")
        return hit

    async def daydream(self, asleep):
        """Two random words + two random memories -> three ideas -> one question; if it's worth asking, your friend
        asks it out loud (waking up if asleep). Otherwise they go to sleep (or keep sleeping)."""
        self.daydreaming = True
        name, model = self.cfg["character"]["name"], self.cfg["subconscious"]["model"]
        try:
            words = random.sample(daydream_words(), 2)
            mems = self.a.memory.random(2)
            v = {"name": name, "identity": self.a.identity().strip(), "about_you": self.a.about_you(),
                 "words": ", ".join(words), "picked": "\n".join(f"- {m['memory']}" for m in mems)}
            pipeline.remember_values("daydream", v)
            out = await self.a.llm.json_chat(model, pipeline.render("daydream", v),
                                             pipeline.answer_schema("daydream", self.cfg), temperature=0.9,
                                             max_tokens=300, purpose="DAYDREAM")
            question = " ".join(str(out.get("question", "")).split())[:300]
            verdict = {}
            if question:
                v2 = {"name": name, "about_you": self.a.about_you(), "question": question,
                      "recent": self.a.convo.recent(6)}
                pipeline.remember_values("worth", v2)
                verdict = await self.a.llm.json_chat(model, pipeline.render("worth", v2),
                                                     pipeline.answer_schema("worth", self.cfg), temperature=0.1,
                                                     max_tokens=60, purpose="DAYDREAM-WORTH")
            bar = float((self.cfg.get("daydream") or {}).get("bar", 6))
            worth = (bool(question) and not verdict.get("already_talked_about")
                     and min(float(verdict.get("sense", 0) or 0), float(verdict.get("interest", 0) or 0)) >= bar)
            TRACE("DAYDREAM", f"{' + '.join(words)} + {len(mems)} memories -> a question: "
                              f"{'worth asking' if worth else 'not worth it'}", question=question, ideas=out.get("ideas"),
                  verdict=verdict)
            still = (self.state == ("SLEEPING" if asleep else "IDLE") and not self.in_speech
                     and self.ws is not None and self.window_visible)
            if worth and still:
                if asleep:
                    self._stop_sleep_work()
                self.last_activity = time.monotonic()
                tid = await self._begin_turn(filler=False)
                recent = self.a.convo.recent(int(self.cfg["conversation"]["recent_turns"]))
                past = situation.text(self.a.state)
                emotion = self.a.subconscious.emotion
                v3 = {**self.reply_values("", recent, emotion, [], past, False), "question": question}
                pipeline.remember_values("ask", v3)
                await self._say(tid, pipeline.render("ask", v3), emotion, None, time.perf_counter(), daydream=True)
            elif not asleep and self.state == "IDLE" and not self.in_speech:
                await self._fall_asleep()
        except Exception as e:
            log.warning("daydream failed: %s", e)
            TRACE("DAYDREAM", f"FAILED: {e}")
            if not asleep and self.state == "IDLE" and not self.in_speech:
                await self._fall_asleep()
        finally:
            self.daydreaming = False

    async def _window_work(self):
        """Messages that scrolled out of the context window: update the summary, keep crucial memories."""
        async with self.mem_lock:
            try:
                await process_evicted(self.cfg, self.a.llm, self.a.memory, self.a.convo, self.a.state,
                                      self.a.archive_path, self.a.identity(), self.a.about_you_path())
                await self.a.subconscious.backfill()        # new memories: findable by meaning straight away
                await self._about_you_early()
            except Exception as e:
                log.warning("window processing failed: %s", e)
                TRACE("WINDOW", f"FAILED: {e}")

    async def _about_you_early(self):
        """About the User is updated after every reply (in the background), not only when lines leave the conversation
        40 lines later: told "I'm Steve", your friend knows it right away and stops asking."""
        path = self.a.about_you_path()
        if not path or not may_update_about_you(self.cfg):
            return
        recent = self.a.convo.recent(2)
        if not recent or recent[0]["role"] != "user":
            return
        name = self.cfg["character"]["name"]
        text = "\n".join(f"{'User' if r['role'] == 'user' else name}: {r['text']}" for r in recent)
        await update_about_you(self.a.llm, self.cfg["subconscious"]["model"], name, self.cfg, text, path)

    async def _sleep_work(self):
        try:
            async with self.mem_lock:
                report = await sleep_maintenance(self.cfg, self.a.llm, self.a.memory, self.a.convo,
                                                 self.a.state, self.a.archive_path, self.a.about_you_path())
            if report:
                await self.send({"type": "sleep_report", **report})
        except asyncio.CancelledError:
            log.info("sleep work interrupted: woke up")
            raise

    async def quiet(self):
        """Stop talking/thinking/sleeping now (used when switching friend or starting fresh)."""
        if self.state in ("THINKING", "SPEAKING"):
            await self.interrupt()
        self._stop_sleep_work()
        self.carry_frames, self.turn_audio = [], []
        self._reset_audio()
        self.last_activity = time.monotonic()
        await self.set_state("IDLE")

    def _stop_sleep_work(self):
        if self.sleep_task and not self.sleep_task.done():
            self.sleep_task.cancel()


DAYDREAM_WORDS = os.path.join(os.path.dirname(__file__), "daydream_words.txt")


def daydream_words():
    with open(DAYDREAM_WORDS, encoding="utf-8") as f:
        words = [w.strip() for w in f if w.strip() and not w.startswith("#")]
    return words if len(words) >= 2 else ["moon", "pancake"]
