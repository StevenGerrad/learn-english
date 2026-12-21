"""语音服务层：单词持久化准入策略（``extract_persistable_word``）的单元测试。"""

from __future__ import annotations

import unittest

from backend.speech.word_persistence_policy import extract_persistable_word


class TestWordPersistencePolicy(unittest.TestCase):
    """验证仅允许单个英文单词落盘，短语搭配与完整句子一律拒绝落盘。"""

    def test_extract_persistable_word_accepts_single_words(self) -> None:
        """测试单个英文单词（含连字符、撇号及首尾标点）能正确规范化提取。"""
        self.assertEqual(extract_persistable_word("  Remedial. "), "remedial")
        self.assertEqual(extract_persistable_word("self-control"), "self-control")
        self.assertEqual(extract_persistable_word("don't!"), "don't")

    def test_extract_persistable_word_rejects_phrases_and_sentences(self) -> None:
        """测试短语搭配、完整句子与纯符号均返回 ``None``。"""
        self.assertIsNone(extract_persistable_word("remedial action"))
        self.assertIsNone(extract_persistable_word("We took immediate remedial action."))
        self.assertIsNone(extract_persistable_word("12345"))
        self.assertIsNone(extract_persistable_word("   "))


if __name__ == "__main__":
    unittest.main()
