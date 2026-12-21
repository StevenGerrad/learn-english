"""存储层：单词音频持久化仓储（``FileWordAudioRepository``）的单元测试。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend.storage.word_audio_repository import FileWordAudioRepository


class TestFileWordAudioRepository(unittest.TestCase):
    """验证单词音频实体的本地磁盘原子写入与读取往返一致性。"""

    def test_save_and_load_roundtrip(self) -> None:
        """测试写入 ``.wav`` 后能按单词和口音准确读回实体，未命中口音返回 ``None``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo = FileWordAudioRepository(Path(tmp_dir))
            saved_path = repo.save("remedial", "us", b"RIFF_WAV_DATA", "audio/wav")
            self.assertTrue(saved_path.is_file())
            self.assertEqual(saved_path.name, "remedial.wav")

            loaded = repo.load("remedial", "us")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.word, "remedial")
            self.assertEqual(loaded.accent, "us")
            self.assertEqual(loaded.audio_bytes, b"RIFF_WAV_DATA")
            self.assertEqual(loaded.media_type, "audio/wav")
            self.assertIsNone(repo.load("remedial", "uk"))


if __name__ == "__main__":
    unittest.main()
