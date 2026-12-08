"""Local speech-to-text: NVIDIA Parakeet TDT 0.6B (int8) through sherpa-onnx.

Runs on the CPU, entirely on this machine. Unlike Whisper it only processes
the audio it is given (no fixed 30 s window), so a 2-3 s command takes about
1.5 s on an i5-8500.
"""

from __future__ import annotations

import io
import threading
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000


def decode_audio(data: bytes) -> np.ndarray:
    """Any browser recording (webm/opus, ogg, mp4/aac, wav) -> 16 kHz mono float32."""
    import av  # PyAV bundles its own ffmpeg libraries

    chunks = []
    with av.open(io.BytesIO(data)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("no audio track in the recording")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        raise ValueError("the recording is empty")
    return np.concatenate(chunks).astype(np.float32)


class Transcriber:
    def __init__(self, model_dir: str | Path, threads: int = 6):
        import sherpa_onnx

        d = Path(model_dir)
        self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            num_threads=threads,
            model_type="nemo_transducer",
            decoding_method="greedy_search",
        )
        self._lock = threading.Lock()   # one decode at a time: it already uses every core

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size < SAMPLE_RATE // 4:
            return ""
        # Pad a little silence: the model drops a final word that ends right at the edge.
        audio = np.concatenate([audio, np.zeros(SAMPLE_RATE // 4, dtype=np.float32)])
        with self._lock:
            stream = self._rec.create_stream()
            stream.accept_waveform(SAMPLE_RATE, audio)
            self._rec.decode_stream(stream)
            return stream.result.text.strip()
