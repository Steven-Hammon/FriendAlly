"""Kokoro TTS: text -> float32 mono audio at 24 kHz."""
import threading

import numpy as np

SAMPLE_RATE = 24000

# Kokoro-82M voices (first letter = language, second = f/m). Grades from the model card.
VOICES = {
    "af_heart": "US female - Heart (A)", "af_bella": "US female - Bella (A-)",
    "af_nicole": "US female - Nicole (whispery)", "af_aoede": "US female - Aoede",
    "af_kore": "US female - Kore", "af_sarah": "US female - Sarah", "af_alloy": "US female - Alloy",
    "af_nova": "US female - Nova", "af_sky": "US female - Sky", "af_jessica": "US female - Jessica",
    "af_river": "US female - River",
    "am_michael": "US male - Michael", "am_fenrir": "US male - Fenrir", "am_puck": "US male - Puck",
    "am_echo": "US male - Echo", "am_eric": "US male - Eric", "am_liam": "US male - Liam",
    "am_onyx": "US male - Onyx", "am_adam": "US male - Adam",
    "bf_emma": "UK female - Emma", "bf_isabella": "UK female - Isabella",
    "bf_alice": "UK female - Alice", "bf_lily": "UK female - Lily",
    "bm_george": "UK male - George", "bm_fable": "UK male - Fable",
    "bm_lewis": "UK male - Lewis", "bm_daniel": "UK male - Daniel",
}


class KokoroTTS:
    def __init__(self, voice="af_heart", speed=1.0, device="cuda"):
        import torch
        from kokoro import KModel
        device = device if torch.cuda.is_available() else "cpu"
        self.model = KModel(repo_id="hexgrad/Kokoro-82M").to(device).eval()
        self.voice, self.speed = voice, speed
        self.pipelines = {}
        self.lock = threading.Lock()

    def _pipeline(self, voice):
        from kokoro import KPipeline
        lang = voice[0]
        if lang not in self.pipelines:
            self.pipelines[lang] = KPipeline(lang_code=lang, repo_id="hexgrad/Kokoro-82M", model=self.model)
        return self.pipelines[lang]

    def stream(self, text, emotion_label=None, style=None, should_stop=lambda: False):
        """Same interface as QwenTTS.stream (Kokoro has no emotion control: one chunk, emotion ignored)."""
        yield self.synth(text)

    def synth(self, text: str, voice=None, speed=None, emotion_label=None, style=None) -> np.ndarray:
        voice = voice or self.voice
        with self.lock:
            parts = [a.numpy() if hasattr(a, "numpy") else np.asarray(a)
                     for _, _, a in self._pipeline(voice)(text, voice=voice, speed=speed or self.speed)
                     if a is not None]
        return np.concatenate(parts).astype(np.float32) if parts else np.zeros(0, np.float32)


def make_tts(cfg: dict, reference=None):
    """tts.backend: 'qwen3-clone' (the friend's voice cloned from their reference clip + emotion, ~5 GB),
    'qwen3-clone-small' (the same, smaller model, ~3.3 GB), 'qwen3-tts' (voice designed every sentence, ~4.6 GB),
    'kokoro' (fast, flat, tiny) or 'none' (text only). reference: (wav path, what is said in it) for cloning."""
    if cfg.get("backend") == "none":
        return None
    if cfg.get("backend") in ("qwen3-clone", "qwen3-clone-small"):
        from adapters.tts_qwen import CLONE_MODEL, CLONE_SMALL, QwenCloneTTS
        q = cfg.get("qwen", {})
        return QwenCloneTTS(reference[0], reference[1],
                            CLONE_SMALL if cfg["backend"] == "qwen3-clone-small" else CLONE_MODEL,
                            q.get("chunk_size", 8), float(q.get("clone_temperature", 0.9)),
                            bool(q.get("clone_emotion", True)))
    if cfg.get("backend") == "qwen3-tts":
        from adapters.tts_qwen import QwenTTS
        q = cfg.get("qwen", {})
        return QwenTTS(q.get("voice_description", "A cute 14-year-old girl."),
                       q.get("model", "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"), q.get("chunk_size", 8),
                       float(q.get("temperature", 0.7)))
    return KokoroTTS(cfg.get("voice", "af_heart"), float(cfg.get("speed", 1.0)))
