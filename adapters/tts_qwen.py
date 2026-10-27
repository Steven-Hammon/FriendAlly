"""Qwen3-TTS VoiceDesign (via faster-qwen3-tts): an emotional voice described in plain words.

Each call gets an instruction = voice description + an emotion direction built from the creature's
current emotion ("strongly sad" -> "Speak in a very sad, with a heavy, tearful voice ... tone.").
Audio streams out in ~0.7 s chunks so speech can start before the sentence is finished.
"""
import logging
import threading

import numpy as np

log = logging.getLogger("tts")


def _quiet_sox():
    """The Qwen3-TTS package imports the `sox` library, which looks for the SoX program at import and prints "SoX
    could not be found!" (plus a "'sox' is not recognized" line) when it isn't installed. Only the 25 Hz tokenizer
    uses it; FriendAlly's 12 Hz voices never do. Without SoX: a quiet stand-in, so the console stays clean."""
    import shutil
    import sys
    import types
    if "sox" in sys.modules or shutil.which("sox"):
        return
    stub = types.ModuleType("sox")
    stub.NO_SOX = True

    class Transformer:
        def __init__(self, *a, **k):
            raise RuntimeError("SoX isn't installed (only Qwen's 25 Hz tokenizer needs it)")
    stub.Transformer = Transformer
    sys.modules["sox"] = stub


_quiet_sox()

SAMPLE_RATE = 24000
DEFAULT_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"

# How a voice actor would be directed for each emotion word: the DELIVERY only. VoiceDesign re-creates the voice
# from the instruction for every sentence, so words about the voice itself ("a heavy, tearful voice", "shouting")
# made it drift between lines (a cute girl one line, a grown woman the next). Unknown (user-added) emotions are
# passed through as-is, so any configured emotion works.
DIRECTION = {
    "neutral": "calm and natural, like chatting with a close friend",
    "happy": "happy and warm, smiling", "amused": "amused, with a little laugh",
    "affectionate": "soft, tender and affectionate", "love": "soft, tender and loving",
    "curious": "curious and intrigued", "thinking": "thoughtful, slower, pausing a little",
    "excited": "excited and bubbly, a bit faster", "hopeful": "hopeful and gentle",
    "proud": "proud and beaming", "smug": "smug and teasing", "embarrassed": "embarrassed and a bit flustered",
    "blushing": "shy and flustered", "nervous": "nervous, a little hesitant",
    "confused": "confused and uncertain", "worried": "worried and anxious",
    "afraid": "scared and shaky", "scared": "scared and shaky", "sad": "sad and slower",
    "crying": "very sad, tearful and slow", "despondent": "low, flat and tired", "lonely": "quiet and wistful",
    "hurt": "hurt and upset", "offended": "offended and hurt", "jealous": "jealous and sulky",
    "pouting": "sulky and pouting", "grumpy": "grumpy and short", "annoyed": "annoyed and short",
    "betrayed": "deeply hurt", "irritated": "irritated and annoyed", "angry": "angry and sharp",
    "rage": "furious, loud and sharp", "furious": "furious, loud and sharp", "resentful": "bitter and resentful",
    "hateful": "cold and hostile", "disgusted": "disgusted, \"eww\"", "bored": "bored and flat",
    "laughing": "laughing and giggly", "mischievous": "mischievous and playful", "shocked": "shocked and stunned",
    "surprised": "surprised and amazed",
}
LEVEL = {"slightly": "slightly ", "moderately": "", "strongly": "very ", "intensely": "extremely "}
THINKING = "Thinking out loud to yourself, hesitating softly."
SAME_VOICE = "Exactly the same voice in every line; only the delivery changes."


def direction_for(emotion_label):
    """'intensely sad' -> 'Exactly the same voice in every line; only the delivery changes: extremely sad and
    slower.'  Emotions can be phrases ("angry or hateful"): each word is looked up."""
    if not emotion_label:
        return f"{SAME_VOICE} Delivery: {DIRECTION['neutral']}."
    parts = emotion_label.split()
    level, emo = (parts[0], " ".join(parts[1:])) if len(parts) > 1 and parts[0] in LEVEL else ("", emotion_label)
    words = [w.strip(",") for w in emo.replace(" or ", ",").split(",") if w.strip(" ,")]
    how = next((DIRECTION[w.strip()] for w in words if w.strip() in DIRECTION), emo)
    return f"{SAME_VOICE} Delivery: {LEVEL.get(level, '')}{how}."


CLONE_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
CLONE_SMALL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
# What a voice made from a description says (the friend's reference clip); about 7-9 seconds.
REFERENCE_TEXT = ("Hi, I'm {name}. I love chatting about anything and everything, and I'm always happy to hear "
                  "about your day.")


def load_model(model):
    import torch
    from faster_qwen3_tts import FasterQwen3TTS
    from huggingface_hub import snapshot_download
    try:
        path = snapshot_download(model, local_files_only=True)
    except Exception:
        path = snapshot_download(model)            # first run: download (~4.3 GB, the small one ~2 GB)
    return FasterQwen3TTS.from_pretrained(path, device="cuda", dtype=torch.bfloat16)


def capped(gen, text, should_stop):
    """Yield a generation's chunks. On text it can't read (symbols, another language, leftover reasoning) the voice
    model can run on with near-silence for many seconds: stop at about twice the time the sentence could take."""
    cap_s, total = 3 + 0.12 * len(text), 0.0
    try:
        for audio, sr, _ in gen:
            if should_stop():
                break
            a = np.asarray(audio, dtype=np.float32)
            total += len(a) / sr
            yield a
            if total > cap_s:
                log.warning("voice ran %.1f s on %d characters: stopped", total, len(text))
                break
    finally:
        gen.close()


class QwenTTS:
    """Voice design: every sentence is made fresh from the description (the voice can drift a little)."""
    kind = "design"

    def __init__(self, voice_description, model=DEFAULT_MODEL, chunk_size=8, temperature=0.7):
        self.model = load_model(model)
        self.voice_description = voice_description.strip()
        self.chunk_size = int(chunk_size)
        self.temperature = float(temperature)     # lower = steadier voice (0.9 = Qwen's default, livelier)
        self.seed = 1234                          # every line starts from the same random state
        self.voice, self.speed = "qwen", 1.0      # for logs / API symmetry with Kokoro
        self.lock = threading.Lock()
        for _ in self.stream("Hello there, it's nice to meet you."):
            pass                                   # captures CUDA graphs now, not on the first reply

    def instruct(self, emotion_label=None, style=None):
        return f"{self.voice_description} {style or direction_for(emotion_label)}"

    def stream(self, text, emotion_label=None, style=None, should_stop=lambda: False):
        """Yields float32 chunks. should_stop() is checked between chunks (barge-in)."""
        import torch
        with self.lock:
            torch.manual_seed(self.seed)
            gen = self.model.generate_voice_design_streaming(
                text=text, instruct=self.instruct(emotion_label, style), language="English",
                chunk_size=self.chunk_size, temperature=self.temperature)
            yield from capped(gen, text, should_stop)

    def synth(self, text, voice=None, speed=None, emotion_label=None, style=None):
        parts = list(self.stream(text, emotion_label, style))
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)

    def takes(self, description, text, seeds):
        """A few versions of a voice from a description (for "Make takes"): [(seed, audio)]."""
        import torch
        out = []
        with self.lock:
            for seed in seeds:
                torch.manual_seed(seed)
                gen = self.model.generate_voice_design_streaming(
                    text=text, instruct=f"{description.strip()} {direction_for('neutral')}", language="English",
                    chunk_size=self.chunk_size, temperature=0.7)
                parts = list(capped(gen, text, lambda: False))
                out.append((seed, np.concatenate(parts) if parts else np.zeros(1, np.float32)))
        return out


class QwenCloneTTS:
    """Voice cloning (Qwen3-TTS Base): every sentence copies the friend's reference clip, so the voice stays the
    same; the emotion is given as an instruction (tested: as steady as without it, and more expressive)."""
    kind = "clone"

    def __init__(self, ref_audio, ref_text, model=CLONE_MODEL, chunk_size=8, temperature=0.9, emotion=True):
        self.model = load_model(model)
        self.model_name = model
        self.chunk_size = int(chunk_size)
        self.temperature = float(temperature)     # 0.9 = Qwen's own; the reference keeps the voice steady
        self.emotion = bool(emotion)
        self.seed = 1234
        self.voice, self.speed = "qwen-clone", 1.0
        self.lock = threading.Lock()
        self.set_reference(ref_audio, ref_text)
        for _ in self.stream("Hello there, it's nice to meet you."):
            pass                                   # captures CUDA graphs now, not on the first reply

    def set_reference(self, ref_audio, ref_text):
        """The friend's voice: a clip and what is said in it (another friend = another clip, no reload)."""
        with self.lock:
            self.prompt = self.model.model.create_voice_clone_prompt(ref_audio=str(ref_audio), ref_text=ref_text)
            self.reference = (str(ref_audio), ref_text)

    def stream(self, text, emotion_label=None, style=None, should_stop=lambda: False):
        import torch
        instruct = style or (direction_for(emotion_label) if self.emotion else None)
        with self.lock:
            torch.manual_seed(self.seed)
            gen = self.model.generate_voice_clone_streaming(
                text=text, language="English", voice_clone_prompt=self.prompt, chunk_size=self.chunk_size,
                temperature=self.temperature, top_k=50, top_p=1.0, repetition_penalty=1.05, instruct=instruct)
            yield from capped(gen, text, should_stop)

    def synth(self, text, voice=None, speed=None, emotion_label=None, style=None):
        parts = list(self.stream(text, emotion_label, style))
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)
