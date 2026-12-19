"""Kokoro 本地语音引擎 WAV 编码与缺失模型降级提示的单元测试。"""

from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
import wave

from backend.common.errors import ExternalServiceError
from backend.speech.dto.speech_service_dto import SpeakParam
from backend.speech.kokoro_engine import KokoroSpeechEngine, encode_pcm_to_wav


class TestKokoroEngine(unittest.TestCase):
    """验证 PCM 转 WAV 编码器与缺失模型时的明确异常行为。"""

    def test_encode_pcm_to_wav_produces_valid_header(self) -> None:
        """测试编码生成的 WAV 字节流具备正确的声道数、位宽与采样率。"""
        wav_bytes = encode_pcm_to_wav([0.0, 0.5, -0.5, 1.0, -1.0], sample_rate=24000)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            self.assertEqual(wav_file.getnchannels(), 1)
            self.assertEqual(wav_file.getsampwidth(), 2)
            self.assertEqual(wav_file.getframerate(), 24000)
            self.assertEqual(wav_file.getnframes(), 5)

    def test_synthesize_raises_when_model_files_missing(self) -> None:
        """测试模型目录缺少 ONNX 权重文件时抛出 ``ExternalServiceError``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            engine = KokoroSpeechEngine(Path(tmp_dir))
            with self.assertRaises(ExternalServiceError):
                engine.synthesize(SpeakParam(text="remedial", accent="us"))


if __name__ == "__main__":
    unittest.main()
