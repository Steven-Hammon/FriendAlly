"""Speech-to-text adapters. Each takes float32 mono 16 kHz audio and returns text."""
import base64
import io
import os
import re
import threading
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf


def _use_torch_cuda_dlls():
    # faster-whisper (CTranslate2) needs cuBLAS/cuDNN; PyTorch already ships them.
    try:
        import torch
        lib = os.path.join(os.path.dirname(torch.__file__), "lib")
        os.environ["PATH"] = lib + os.pathsep + os.environ.get("PATH", "")
        os.add_dll_directory(lib)
    except Exception:
        pass


class WhisperSTT:
    def __init__(self, model="small.en", device="cuda"):
        _use_torch_cuda_dlls()
        from faster_whisper import WhisperModel
        compute = "float16" if device == "cuda" else "int8"
        self.model = WhisperModel(model, device=device, compute_type=compute)
        self.english_only = model.endswith(".en")
        self.lock = threading.Lock()

    def transcribe(self, audio: np.ndarray) -> str:
        with self.lock:
            segments, _ = self.model.transcribe(
                audio, language="en" if self.english_only else None, beam_size=1,
                condition_on_previous_text=False, without_timestamps=True, vad_filter=False)
            return " ".join(s.text.strip() for s in segments).strip()


class OllamaASR:
    """Qwen3-ASR (or similar) served by Ollama: base64 WAV sent in the `images` field."""

    def __init__(self, model="frozenlab/qwen3-asr:0.6b", host="http://localhost:11434"):
        self.model, self.host = model, host
        self.client = httpx.Client(timeout=60)
        self.lock = threading.Lock()

    def transcribe(self, audio: np.ndarray) -> str:
        buf = io.BytesIO()
        sf.write(buf, audio, 16000, format="WAV", subtype="PCM_16")
        payload = {"model": self.model, "stream": False, "keep_alive": -1, "options": {"num_ctx": 2048},
                   "messages": [{"role": "user", "content": "",
                                 "images": [base64.b64encode(buf.getvalue()).decode()]}]}
        with self.lock:
            r = self.client.post(f"{self.host}/api/chat", json=payload)
        r.raise_for_status()
        text = r.json()["message"]["content"]
        if "<asr_text>" in text:
            text = text.split("<asr_text>", 1)[1]
        return re.sub(r"</?asr_text>", "", text).strip()


class PhononSTT:
    """Phonon-2 (Fermion Research, CC-BY-4.0) on the processor: as accurate as Qwen3-ASR in our test, ~0.3 s
    slower per reply, and no graphics memory. English only. Model folder: models/phonon-2 (model.fermion)."""

    def __init__(self, model_dir="models/phonon-2"):
        import fermion
        if not (Path(model_dir) / "model.fermion").exists():
            raise FileNotFoundError(f"Phonon-2 isn't downloaded ({model_dir} has no model.fermion)")
        self.speech = fermion.load_speech(str(model_dir))
        self.lock = threading.Lock()

    def transcribe(self, audio: np.ndarray) -> str:
        with self.lock:
            out = self.speech.transcribe_array(np.asarray(audio, np.float32))
        text = out[0] if isinstance(out, tuple) else (out.get("text", "") if isinstance(out, dict) else str(out))
        return text.strip()


def make_stt(cfg: dict, ollama_host: str):
    if cfg.get("backend") == "none":                 # no hearing: type to talk
        return None
    if cfg.get("backend") == "ollama-asr":
        return OllamaASR(cfg.get("model", "frozenlab/qwen3-asr:0.6b"), ollama_host)
    if cfg.get("backend") == "phonon":
        return PhononSTT(cfg.get("phonon_dir", "models/phonon-2"))
    return WhisperSTT(cfg.get("model", "small.en"), cfg.get("device", "cuda"))
