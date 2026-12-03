from __future__ import annotations

import io
import logging
import threading
import time
from typing import List, Optional
import wave

logger = logging.getLogger(__name__)

try:
    import sounddevice as sd  # type: ignore
except ImportError:
    sd = None  # type: ignore

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


def pcm16_to_wav_bytes(pcm_int16: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw little-endian 16-bit PCM bytes into an in-memory WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_int16)
    return buf.getvalue()


class AudioRecorder:
    """16kHz mono int16 PCM microphone recorder via sounddevice (optional dep)."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        max_record_sec: float = 12.0,
        device_index: int = -1,
    ) -> None:
        self.sample_rate = sample_rate
        self.max_record_sec = max(1.0, float(max_record_sec))
        self.device_index = device_index
        self._lock = threading.Lock()
        self._stream = None
        self._chunks: List[bytes] = []
        self._recording = False
        self._started_at = 0.0
        self.unavailable_reason = ""
        self.available = self._check_available()

    def _check_available(self) -> bool:
        if sd is None:
            self.unavailable_reason = "sounddevice not installed"
            return False
        try:
            devices = sd.query_devices()
            has_input = any(d.get("max_input_channels", 0) > 0 for d in devices)
            if not has_input:
                self.unavailable_reason = "no input microphone found"
                return False
            return True
        except Exception as exc:
            self.unavailable_reason = f"audio device error: {exc}"
            return False

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(self) -> bool:
        if not self.available:
            return False
        with self._lock:
            if self._recording:
                return True
            self._chunks = []
            self._started_at = time.time()
            device = None if self.device_index < 0 else self.device_index

            def _callback(indata, frames, time_info, status) -> None:
                if not self._recording:
                    return
                if time.time() - self._started_at > self.max_record_sec:
                    return
                self._chunks.append(bytes(indata))

            try:
                self._stream = sd.RawInputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="int16",
                    device=device,
                    callback=_callback,
                )
                self._recording = True
                self._stream.start()
                return True
            except Exception as exc:
                logger.warning("Failed to start audio recording: %s", exc)
                self._recording = False
                self._stream = None
                self.unavailable_reason = str(exc)
                return False

    def stop(self) -> bytes:
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            chunks = self._chunks
            self._chunks = []

        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

        return b"".join(chunks)
