"""工程化「词汇/词组 vs 完整句子」范围分类器的单元测试。"""

from __future__ import annotations

import unittest

from backend.grounding.scope_classifier import (
    classify_lookup_scope,
    extract_phrase_content_words,
    normalize_lookup_term,
)


class TestScopeClassifier(unittest.TestCase):
    """验证单词、长习语词组与无标点整句的边界判定逻辑。"""

    def test_single_word_and_short_phrase_are_lexical(self) -> None:
        """测试单词、带尾句号单词与常见动词/名词短语均判为 ``lexical``。"""
        for sample in ("conduct", "conduct.", "break down", "thermal runaway protection", "put up with"):
            scope, reason = classify_lookup_scope(sample)
            self.assertEqual(scope, "lexical", msg=f"unexpected sentence for {sample!r}")
            self.assertIsNone(reason)

    def test_multiword_idiom_hitting_offline_dictionary_is_lexical(self) -> None:
        """测试词数较多但命中离线词典整条词条的习语准确判为 ``lexical``。"""
        known_idioms = {"a blessing in disguise", "by the skin of one's teeth", "out of the question"}
        for sample in known_idioms:
            scope, reason = classify_lookup_scope(
                sample,
                has_dictionary_entry=lambda term: term.lower() in known_idioms,
            )
            self.assertEqual(scope, "lexical", msg=f"idiom misclassified: {sample!r}")
            self.assertIsNone(reason)

    def test_unpunctuated_full_sentences_are_detected(self) -> None:
        """测试未选中句末标点的完整主谓句、缩写谓语句与从句均准确判为 ``sentence``。"""
        samples = (
            "We need to conduct a thorough review",
            "It doesn't make sense",
            "The board will review the spec",
            "She conducted the meeting smoothly",
            "ship early because customers expect it",
            "This sentence has far more than eight English words without punctuation",
        )
        for sample in samples:
            scope, reason = classify_lookup_scope(sample)
            self.assertEqual(scope, "sentence", msg=f"sentence missed: {sample!r}")
            self.assertIsNotNone(reason)

    def test_punctuated_sentences_are_detected(self) -> None:
        """测试包含句末或分句标点的完整句子判为 ``sentence``。"""
        for sample in ("We conducted a test.", "Is this ready?", "Wait, hold on"):
            scope, _ = classify_lookup_scope(sample)
            self.assertEqual(scope, "sentence")

    def test_normalize_lookup_term_trims_outer_punctuation(self) -> None:
        """测试查询词规范化会剥离首尾噪声标点并统一弯撇号。"""
        self.assertEqual(normalize_lookup_term("  “conduct.” "), "conduct")
        self.assertEqual(normalize_lookup_term("one’s teeth"), "one's teeth")

    def test_extract_phrase_content_words_filters_stopwords_and_caps_count(self) -> None:
        """测试词组分词提取会剔除虚词并按顺序最多保留 3 个核心实词。"""
        self.assertEqual(extract_phrase_content_words("firm grasp"), ["firm", "grasp"])
        self.assertEqual(
            extract_phrase_content_words("a firm grasp of the core fundamentals"),
            ["firm", "grasp", "core"],
        )
        self.assertEqual(extract_phrase_content_words("in the nick of time"), ["nick", "time"])


if __name__ == "__main__":
    unittest.main()
