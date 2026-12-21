"""划词服务层：跨平台段落边界 ±30 词语境提取器的单元测试（不依赖任何系统原生 API）。"""

from __future__ import annotations

import unittest

from backend.lookup.context_extractor import extract_context_window, is_pdf_window_title


class TestContextExtractor(unittest.TestCase):
    """验证 PDF 标题识别与同段落前后 30 词语境锚定提取。"""

    def test_is_pdf_window_title_detects_windows_and_macos_pdf_viewers(self) -> None:
        """测试常见 Windows 与 macOS PDF 阅读器窗口标题均能准确识别。"""
        self.assertTrue(is_pdf_window_title("Word_Power_Made_Easy.pdf - Personal - Microsoft Edge"))
        self.assertTrue(is_pdf_window_title("document.PDF - Adobe Acrobat Reader"))
        self.assertTrue(is_pdf_window_title("paper.pdf — Preview"))
        self.assertFalse(is_pdf_window_title("GitHub - StevenGerrad/learn-english - Microsoft Edge"))
        self.assertFalse(is_pdf_window_title("launcher.py - learn-english - PyCharm"))

    def test_extract_context_window_limits_30_words_and_stops_at_newline(self) -> None:
        """测试前后最多保留 30 个完整词、遇段落换行停止，且以 ``[[...]]`` 标出选中词。"""
        prev_para = "Previous paragraph should never leak into this context."
        before_40 = " ".join(f"pre{i}" for i in range(40))
        after_40 = " ".join(f"post{i}" for i in range(40))
        next_para = "Next paragraph must not appear either."
        surrounding = f"{prev_para}\n{before_40} frustration {after_40}\n{next_para}"

        ctx = extract_context_window(surrounding, "frustration", window_words=30)
        self.assertIsNotNone(ctx)
        assert ctx is not None
        self.assertIn("[[frustration]]", ctx)
        self.assertNotIn("Previous paragraph", ctx)
        self.assertNotIn("Next paragraph", ctx)
        self.assertNotIn("pre9 ", ctx)
        self.assertIn("pre10 ", ctx)
        self.assertIn("post29", ctx)
        self.assertNotIn("post30", ctx)

    def test_extract_context_window_returns_none_when_target_missing(self) -> None:
        """测试周边文本中找不到目标词时返回 ``None``，防止错位语境污染提示词。"""
        self.assertIsNone(
            extract_context_window("completely unrelated paragraph here", "frustration")
        )


if __name__ == "__main__":
    unittest.main()
