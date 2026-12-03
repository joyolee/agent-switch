from __future__ import annotations

from dataclasses import dataclass
import io
import json
import logging
import os
import tempfile
import time
from typing import Any, Dict, Optional, Sequence
from urllib import request as urllib_request
from urllib.error import URLError
import uuid

from ..config import ASRConfig
from ..router.phonetics import build_hotword_list
from .audio import pcm16_to_wav_bytes

logger = logging.getLogger(__name__)


@dataclass
class ASRResult:
    text: str
    engine: str
    latency_ms: float = 0.0
    language: str = ""
    error: str = ""


class ASREngine:
    name: str = "base"
    available: bool = False
    reason: str = ""

    def set_hotwords(self, hotwords: Sequence[str], custom_aliases: Optional[Sequence[str]] = None) -> None:
        """Optional hook for engines supporting runtime hotword biasing."""
        return None

    def transcribe(self, pcm_int16: bytes, sample_rate: int = 16000) -> ASRResult:
        raise NotImplementedError


class TextFallbackEngine(ASREngine):
    """Graceful fallback when no local or remote ASR backend is configured."""

    name = "text"
    available = False

    def __init__(self, reason: str = "No ASR backend installed; using text command mode.") -> None:
        self.reason = reason

    def transcribe(self, pcm_int16: bytes, sample_rate: int = 16000) -> ASRResult:
        return ASRResult(text="", engine=self.name, error=self.reason)


class OnnxASREngine(ASREngine):
    """Pluggable onnx-asr engine (default: nemo-parakeet-tdt-0.6b-v3)."""

    name = "onnx-asr"

    def __init__(self, model_name: str = "nemo-parakeet-tdt-0.6b-v3") -> None:
        self.model_name = model_name
        self._model: Any = None
        try:
            import onnx_asr  # type: ignore  # noqa: F401

            self.available = True
        except ImportError:
            self.available = False
            self.reason = "onnx-asr not installed (pip install onnx-asr)"

    def _ensure_loaded(self) -> Any:
        if self._model is None:
            import onnx_asr  # type: ignore

            logger.info("Loading onnx-asr model: %s", self.model_name)
            self._model = onnx_asr.load_model(self.model_name)
        return self._model

    def transcribe(self, pcm_int16: bytes, sample_rate: int = 16000) -> ASRResult:
        if not self.available:
            return ASRResult(text="", engine=self.name, error=self.reason)
        if not pcm_int16:
            return ASRResult(text="", engine=self.name)

        t0 = time.perf_counter()
        tmp_path = None
        try:
            model = self._ensure_loaded()
            wav_bytes = pcm16_to_wav_bytes(pcm_int16, sample_rate=sample_rate)
            fd, tmp_path = tempfile.mkstemp(suffix=".wav", prefix="agentswitch_")
            with os.fdopen(fd, "wb") as f:
                f.write(wav_bytes)
            result = model.recognize(tmp_path)
            if isinstance(result, list):
                text = " ".join(str(x) for x in result).strip()
            else:
                text = str(result or "").strip()
            return ASRResult(
                text=text,
                engine=f"{self.name}:{self.model_name}",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except Exception as exc:
            logger.exception("onnx-asr transcription failed")
            return ASRResult(
                text="",
                engine=self.name,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error=str(exc),
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


class FasterWhisperEngine(ASREngine):
    """Pluggable faster-whisper engine tuned for low-latency ZH/EN/DE PTT commands."""

    name = "faster-whisper"

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "",
        initial_prompt: str = "",
        hotwords: str = "",
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = (language or "").strip()
        self._base_prompt = initial_prompt
        self.initial_prompt = initial_prompt
        self.hotwords = (hotwords or "").strip()
        self._model: Any = None
        try:
            import faster_whisper  # type: ignore  # noqa: F401

            self.available = True
        except ImportError:
            self.available = False
            self.reason = "faster-whisper not installed (pip install faster-whisper)"

    def set_hotwords(
        self, hotwords: Sequence[str], custom_aliases: Optional[Sequence[str]] = None
    ) -> None:
        self.hotwords = " ".join(w.strip() for w in hotwords if w and w.strip())
        if custom_aliases:
            nick_str = ", ".join(w.strip() for w in custom_aliases if w and w.strip())
            self.initial_prompt = f"{self._base_prompt} 常用昵称: {nick_str}.".strip()
        else:
            self.initial_prompt = self._base_prompt

    def _ensure_loaded(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel  # type: ignore

            cpu_threads = min(8, os.cpu_count() or 4)
            logger.info(
                "Loading faster-whisper model: %s (device=%s, compute=%s, threads=%d)",
                self.model_size,
                self.device,
                self.compute_type,
                cpu_threads,
            )
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=cpu_threads,
            )
        return self._model

    @staticmethod
    def _pcm16_to_trimmed_float32(pcm_int16: bytes, sample_rate: int = 16000) -> Any:
        """Convert int16 PCM directly to float32 numpy array with fast energy trimming."""
        try:
            import numpy as np  # type: ignore
        except ImportError:
            return None

        audio = np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size == 0:
            return audio

        # Lightweight energy trim (~0.2ms) with 120ms safety padding on both sides
        abs_audio = np.abs(audio)
        peak = float(abs_audio.max())
        if peak < 0.008:
            # Pure silence
            return np.zeros(0, dtype=np.float32)

        threshold = max(0.008, peak * 0.08)
        idx = np.flatnonzero(abs_audio > threshold)
        if idx.size > 0:
            pad = int(sample_rate * 0.12)
            start = max(0, int(idx[0]) - pad)
            end = min(audio.size, int(idx[-1]) + pad)
            audio = audio[start:end]
        return audio

    def transcribe(self, pcm_int16: bytes, sample_rate: int = 16000) -> ASRResult:
        if not self.available:
            return ASRResult(text="", engine=self.name, error=self.reason)
        if not pcm_int16:
            return ASRResult(text="", engine=self.name)

        t0 = time.perf_counter()
        try:
            model = self._ensure_loaded()
            audio_input = self._pcm16_to_trimmed_float32(pcm_int16, sample_rate=sample_rate)
            if audio_input is not None:
                if getattr(audio_input, "size", 0) == 0:
                    return ASRResult(
                        text="",
                        engine=f"{self.name}:{self.model_size}",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )
                source: Any = audio_input
            else:
                source = io.BytesIO(pcm16_to_wav_bytes(pcm_int16, sample_rate=sample_rate))

            segments, info = model.transcribe(
                source,
                language=self.language or None,
                beam_size=1,
                best_of=1,
                temperature=0.0,
                vad_filter=False,
                without_timestamps=True,
                condition_on_previous_text=False,
                max_new_tokens=32,
                initial_prompt=self.initial_prompt or None,
                hotwords=self.hotwords or None,
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
            lang = getattr(info, "language", "") or ""
            return ASRResult(
                text=text,
                engine=f"{self.name}:{self.model_size}",
                language=lang,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except Exception as exc:
            logger.exception("faster-whisper transcription failed")
            return ASRResult(
                text="",
                engine=self.name,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error=str(exc),
            )


class OpenAIASREngine(ASREngine):
    """Pure-stdlib multipart HTTP client for OpenAI-compatible /audio/transcriptions."""

    name = "openai"

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "whisper-1",
        timeout_sec: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_sec = timeout_sec
        self.available = bool(api_key or "127.0.0.1" in base_url or "localhost" in base_url)
        if not self.available:
            self.reason = "OpenAI ASR API key not configured"

    def transcribe(self, pcm_int16: bytes, sample_rate: int = 16000) -> ASRResult:
        if not self.available:
            return ASRResult(text="", engine=self.name, error=self.reason)
        if not pcm_int16:
            return ASRResult(text="", engine=self.name)

        t0 = time.perf_counter()
        wav_bytes = pcm16_to_wav_bytes(pcm_int16, sample_rate=sample_rate)
        boundary = f"----AgentSwitch{uuid.uuid4().hex}"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n'
            f"{self.model}\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="command.wav"\r\n'
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        url = (
            f"{self.base_url}/audio/transcriptions"
            if self.base_url.endswith("/v1")
            else f"{self.base_url}/v1/audio/transcriptions"
        )
        headers = {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            req = urllib_request.Request(url, data=body, headers=headers, method="POST")
            with urllib_request.urlopen(req, timeout=self.timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = str(data.get("text", "")).strip()
            return ASRResult(
                text=text,
                engine=f"{self.name}:{self.model}",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            logger.warning("OpenAI ASR request failed: %s", exc)
            return ASRResult(
                text="",
                engine=self.name,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error=str(exc),
            )


def _apply_hotword_biasing(
    engine: ASREngine,
    config: ASRConfig,
    custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
) -> ASREngine:
    if not config.hotword_biasing:
        return engine
    hw_list = build_hotword_list(custom_aliases, config.extra_hotwords)
    custom_flat = []
    if custom_aliases:
        for vals in custom_aliases.values():
            custom_flat.extend(vals)
    engine.set_hotwords(hw_list, custom_aliases=custom_flat)
    return engine


def create_asr_engine(
    config: ASRConfig,
    *,
    custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
) -> ASREngine:
    """Instantiate the requested ASR engine, degrading gracefully to text mode."""
    choice = (config.engine or "auto").lower()

    if choice == "text":
        return TextFallbackEngine("Configured for text command mode.")

    if choice == "onnx-asr":
        eng = OnnxASREngine(config.onnx_model)
        return _apply_hotword_biasing(eng, config, custom_aliases) if eng.available else TextFallbackEngine(eng.reason)

    if choice == "faster-whisper":
        eng = FasterWhisperEngine(
            config.whisper_model,
            config.whisper_device,
            config.whisper_compute_type,
            language=config.whisper_language,
            initial_prompt=config.whisper_prompt,
        )
        return _apply_hotword_biasing(eng, config, custom_aliases) if eng.available else TextFallbackEngine(eng.reason)

    if choice == "openai":
        eng = OpenAIASREngine(
            base_url=config.openai_base_url,
            api_key=config.openai_api_key,
            model=config.openai_model,
        )
        return _apply_hotword_biasing(eng, config, custom_aliases) if eng.available else TextFallbackEngine(eng.reason)

    # "auto": onnx-asr (default) -> faster-whisper -> openai (if key set) -> text fallback
    for candidate in (
        OnnxASREngine(config.onnx_model),
        FasterWhisperEngine(
            config.whisper_model,
            config.whisper_device,
            config.whisper_compute_type,
            language=config.whisper_language,
            initial_prompt=config.whisper_prompt,
        ),
    ):
        if candidate.available:
            return _apply_hotword_biasing(candidate, config, custom_aliases)

    if config.openai_api_key:
        oa = OpenAIASREngine(
            base_url=config.openai_base_url,
            api_key=config.openai_api_key,
            model=config.openai_model,
        )
        if oa.available:
            return _apply_hotword_biasing(oa, config, custom_aliases)

    return TextFallbackEngine(
        "No local ASR backend installed (onnx-asr / faster-whisper); degraded to text command mode."
    )
