"""单词级音频持久化存储模块的单元测试。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend.speech.word_audio_store import WordAudioStore, extract_persistable_word


class TestWordAudioStore(unittest.TestCase):
    """验证单词判定边界（只持久化单词，不持久化短语/句子）与原子读写。"""

    def test_extract_persistable_word_accepts_single_words(self) -> None:
        """测试单个英文单词（含连字符、撇号及首尾标点）能正确规范化提取。"""
        self.assertEqual(extract_persistable_word("  Remedial. "), "remedial")
        self.assertEqual(extract_persistable_word("self-control"), "self-control")
        self.assertEqual(extract_persistable_word("don't!"), "don't")

    def test_extract_persistable_word_rejects_phrases_and_sentences(self) -> None:
        """测试短语搭配、完整句子与纯符号均返回 ``None``，不落盘。"""
        self.assertIsNone(extract_persistable_word("remedial action"))
        self.assertIsNone(extract_persistable_word("We took immediate remedial action."))
        self.assertIsNone(extract_persistable_word("12345"))
        self.assertIsNone(extract_persistable_word("   "))

    def test_save_and_load_roundtrip(self) -> None:
        """测试单词音频原子写入与读取往返一致。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = WordAudioStore(Path(tmp_dir))
            saved = store.save("remedial", "us", b"RIFF_WAV_DATA", "audio/wav")
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.name, "remedial.wav")

            loaded = store.load("remedial", "us")
            self.assertEqual(loaded, (b"RIFF_WAV_DATA", "audio/wav"))
            self.assertIsNone(store.load("remedial", "uk"))


if __name__ == "__main__":
    unittest.main()
