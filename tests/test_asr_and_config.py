from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import wave

from agent_switch.asr.audio import pcm16_to_wav_bytes
from agent_switch.asr.engines import OpenAIASREngine, TextFallbackEngine, create_asr_engine
from agent_switch.config import ASRConfig, load_config, parse_simple_toml


class TestASRAndConfig(unittest.TestCase):
    def test_simple_toml_parser_and_load_config(self) -> None:
        raw = """
        # Comment line
        [server]
        host = "127.0.0.1"
        port = 19999 # inline comment

        [router]
        recency_half_life_sec = 900.5

        [llm]
        enabled = true
        model = "qwen2.5:7b"
        """
        parsed = parse_simple_toml(raw)
        self.assertEqual(parsed["server"]["port"], 19999)
        self.assertAlmostEqual(parsed["router"]["recency_half_life_sec"], 900.5)
        self.assertTrue(parsed["llm"]["enabled"])

        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(raw, encoding="utf-8")
            cfg = load_config(str(cfg_file))
            self.assertEqual(cfg.server.port, 19999)
            self.assertTrue(cfg.llm.enabled)
            self.assertEqual(cfg.llm.model, "qwen2.5:7b")

    def test_pcm16_to_wav_bytes(self) -> None:
        pcm = b"\x00\x00" * 1600  # 0.1s silence at 16kHz
        wav_data = pcm16_to_wav_bytes(pcm, sample_rate=16000)
        with wave.open(io.BytesIO(wav_data), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnframes(), 1600)

    def test_asr_text_mode_graceful_degradation(self) -> None:
        eng = create_asr_engine(ASRConfig(engine="text"))
        self.assertIsInstance(eng, TextFallbackEngine)
        self.assertFalse(eng.available)
        res = eng.transcribe(b"\x00\x00" * 100)
        self.assertEqual(res.text, "")
        self.assertTrue(bool(res.error))

    def test_openai_asr_multipart_mock(self) -> None:
        eng = OpenAIASREngine(
            base_url="http://127.0.0.1:8000/v1",
            api_key="test-key",
            model="whisper-1",
        )
        self.assertTrue(eng.available)
        fake_resp = MagicMock()
        fake_resp.read.return_value = json.dumps({"text": "切到 Claude"}).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        with patch("urllib.request.urlopen", return_value=fake_resp) as mocked:
            res = eng.transcribe(b"\x00\x00" * 3200, sample_rate=16000)
            self.assertTrue(mocked.called)
            self.assertEqual(res.text, "切到 Claude")
            self.assertEqual(res.error, "")


if __name__ == "__main__":
    unittest.main()
