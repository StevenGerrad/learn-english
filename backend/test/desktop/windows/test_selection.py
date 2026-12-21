"""Windows 桌面适配层：混合取词路由与 64 位 ``SendInput`` 结构体的单元测试。"""

from __future__ import annotations

import ctypes
import sys
import unittest

from backend.lookup.context_extractor import SelectionSnapshot


class _StubReader:
    """用于验证 Windows 混合取词与语境组合逻辑的桩读取器。"""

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

    def read_selection(self) -> SelectionSnapshot:
        """记录调用次数并返回预设选区快照。

        :returns: 预设 :class:`SelectionSnapshot`。
        """
        self.calls += 1
        return SelectionSnapshot(text=self._text, context_sentence=self._context)

    def read_surrounding_text(self, *, word_radius: int = 45) -> str:
        """返回模拟的局部周边段落。

        :param word_radius: 扩展词数半径。
        :returns: 模拟周边段落字符串。
        """
        del word_radius
        return self._surrounding


@unittest.skipUnless(sys.platform == "win32", "Windows 专属 UIA 与 Win32 SendInput 测试")
class TestWindowsSelection(unittest.TestCase):
    """验证 Windows 混合取词路由、UIA 安全读取与 64 位 ``SendInput`` 注入。"""

    def test_hybrid_reader_combines_clipboard_word_and_uia_context_for_pdf(self) -> None:
        """测试 PDF 窗口取剪贴板精准词并组合 UIA 周边段落中的 ``[[目标词]]`` 语境。"""
        from backend.desktop.windows.selection import HybridSelectionReader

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
        from backend.desktop.windows.selection import HybridSelectionReader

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
        from backend.desktop.windows.selection import HybridSelectionReader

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
        from backend.desktop.windows.selection import UiaSelectionReader

        reader = UiaSelectionReader()
        self.assertIsInstance(reader.read_selected_text(), str)

    def test_win64_input_struct_size_and_send_input(self) -> None:
        """测试 64 位 Windows 下 ``_INPUT`` 结构体大小为 40 字节且 ``SendInput`` 返回非 0。"""
        from backend.desktop.windows.selection import _INPUT, _VK_C, _key_event, _send_inputs

        expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(_INPUT), expected_size)
        sent = _send_inputs((_key_event(_VK_C, key_up=True),))
        self.assertEqual(sent, 1)


if __name__ == "__main__":
    unittest.main()
