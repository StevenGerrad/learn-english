"""多策略划词选区与 ±30 词同段落语境提取的单元测试。"""

from __future__ import annotations

import ctypes
import unittest

from backend.desktop.selection import (
    HybridSelectionReader,
    SelectionResult,
    UiaSelectionReader,
    _INPUT,
    _VK_C,
    _key_event,
    _send_inputs,
    extract_context_window,
    is_pdf_window_title,
)


class _StubReader:
    """用于验证混合取词与语境组合逻辑的桩读取器。"""

    def __init__(
        self,
        text: str,
        *,
        context: str | None = None,
        surrounding: str = "",
    ) -> None:
        """初始化桩读取器。

        :param text: 固定返回的选中文本。
        :param context: 固定返回的上下文语境。
        :param surrounding: 模拟 UIA 扩展读取到的局部周边段落。
        """
        #: 预设返回文本
        self._text = text
        #: 预设上下文语境
        self._context = context
        #: 模拟周边段落
        self._surrounding = surrounding
        #: 实际被调用次数
        self.calls: int = 0

    def read_selected_text(self) -> str:
        """记录调用次数并返回预设文本。

        :returns: 预设文本字符串。
        """
        self.calls += 1
        return self._text

    def read_selection(self) -> SelectionResult:
        """记录调用次数并返回预设选区结果。

        :returns: 预设 :class:`SelectionResult`。
        """
        self.calls += 1
        return SelectionResult(text=self._text, context_sentence=self._context)

    def read_surrounding_text(self, *, word_radius: int = 45) -> str:
        """返回模拟的局部周边段落。

        :param word_radius: 扩展词数半径（桩实现中忽略）。
        :returns: 模拟周边段落字符串。
        """
        del word_radius
        return self._surrounding


class TestSelection(unittest.TestCase):
    """验证 PDF 窗口识别、混合取词路由、±30 词段落边界语境提取及 64 位 SendInput。"""

    def test_is_pdf_window_title_detects_pdf_viewers(self) -> None:
        """测试常见 PDF 阅读器与 Edge PDF 标签页标题能够准确命中。"""
        self.assertTrue(is_pdf_window_title("Word_Power_Made_Easy.pdf - Personal - Microsoft Edge"))
        self.assertTrue(is_pdf_window_title("document.PDF - Adobe Acrobat Reader"))
        self.assertTrue(is_pdf_window_title("Foxit PDF Reader"))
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
        """测试周边文本中找不到目标词时返回 ``None``，避免喂给大模型错位语境。"""
        self.assertIsNone(
            extract_context_window("completely unrelated paragraph here", "frustration")
        )

    def test_hybrid_reader_combines_clipboard_word_and_uia_context_for_pdf(self) -> None:
        """测试 PDF 窗口取剪贴板精准词并组合 UIA 周边段落中的 ``[[目标词]]`` 语境。"""
        uia = _StubReader(
            "ration not",
            surrounding="Many learners feel deep frustration when decoding English spelling.",
        )
        clip = _StubReader("frustration")
        reader = HybridSelectionReader(
            uia,
            clip,
            title_provider=lambda: "Logic_of_English.pdf - Microsoft Edge",
        )
        result = reader.read_selection()
        self.assertEqual(result.text, "frustration")
        self.assertEqual(
            result.context_sentence,
            "Many learners feel deep [[frustration]] when decoding English spelling.",
        )
        self.assertEqual(uia.calls, 0)
        self.assertEqual(clip.calls, 1)

    def test_hybrid_reader_prefers_uia_for_normal_apps(self) -> None:
        """测试普通应用优先使用 UIA，命中时不触碰剪贴板通道。"""
        uia = _StubReader("remedial", context="We took [[remedial]] action immediately.")
        clip = _StubReader("should-not-call")
        reader = HybridSelectionReader(
            uia,
            clip,
            title_provider=lambda: "README.md - Visual Studio Code",
        )
        result = reader.read_selection()
        self.assertEqual(result.text, "remedial")
        self.assertEqual(result.context_sentence, "We took [[remedial]] action immediately.")
        self.assertEqual(uia.calls, 1)
        self.assertEqual(clip.calls, 0)

    def test_hybrid_reader_falls_back_when_uia_empty(self) -> None:
        """测试普通应用 UIA 返回空时自动降级走无痕剪贴板还原通道。"""
        uia = _StubReader("")
        clip = _StubReader("ubiquitous")
        reader = HybridSelectionReader(
            uia,
            clip,
            title_provider=lambda: "Some Custom App",
        )
        self.assertEqual(reader.read_selected_text(), "ubiquitous")
        self.assertEqual(uia.calls, 1)
        self.assertEqual(clip.calls, 1)

    def test_uia_reader_returns_str_without_error(self) -> None:
        """测试实机调用 ``UiaSelectionReader`` 安全返回字符串且不抛出异常。"""
        reader = UiaSelectionReader()
        self.assertIsInstance(reader.read_selected_text(), str)

    def test_win64_input_struct_size_and_send_input(self) -> None:
        """测试 64 位 Windows 下 ``_INPUT`` 结构体大小为 40 字节且 ``SendInput`` 返回非 0。"""
        expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(_INPUT), expected_size)
        sent = _send_inputs((_key_event(_VK_C, key_up=True),))
        self.assertEqual(sent, 1)


if __name__ == "__main__":
    unittest.main()
