"""流式 ``<speak>`` 标签增量提取器的单元测试。"""

from __future__ import annotations

import unittest

from backend.lookup.speak_tag_extractor import SpeakTagExtractor


class TestSpeakTagExtractor(unittest.TestCase):
    """验证跨分片 ``<speak>`` 标签提取、默认口音回退与卡片内去重。"""

    def test_feed_extracts_across_chunk_boundaries_and_deduplicates(self) -> None:
        """测试标签被拆散到多个流式分片时仍可正确提取且不重复触发。"""
        extractor = SpeakTagExtractor()
        chunks = [
            '### <speak text="remedial" ',
            'accent="uk">remedial</speak>\n',
            '- <speak text="remedy">remedy</speak>\n',
            '- 重复：<speak text="remedial" accent="uk">remedial</speak>\n',
            '- 例句：<speak text="We took remedial action." accent="us">We took remedial action.</speak>',
        ]

        collected: list[tuple[str, str]] = []
        for chunk in chunks:
            collected.extend(extractor.feed(chunk, default_accent="us"))

        self.assertEqual(
            collected,
            [
                ("remedial", "uk"),
                ("remedy", "us"),
                ("We took remedial action.", "us"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
