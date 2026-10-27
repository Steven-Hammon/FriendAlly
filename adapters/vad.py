"""Silero VAD: speech probability for each 512-sample (32 ms) frame at 16 kHz."""
import numpy as np
import torch
from silero_vad import load_silero_vad

torch.set_num_threads(1)

FRAME = 512
SAMPLE_RATE = 16000
FRAME_MS = FRAME * 1000 // SAMPLE_RATE


class SileroVAD:
    def __init__(self):
        self.model = load_silero_vad()

    def reset(self):
        self.model.reset_states()

    def prob(self, frame: np.ndarray) -> float:
        x = torch.from_numpy(frame.astype(np.float32) / 32768.0)
        with torch.no_grad():
            return float(self.model(x, SAMPLE_RATE).item())
