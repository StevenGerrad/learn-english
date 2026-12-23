"""macOS 桌面适配层：混合取词路由、策略工厂与 AX 安全读取的单元测试。"""

from __future__ import annotations

import sys
import unittest

from backend.lookup.context_extractor import SelectionSnapshot


class _StubReader:
    """用于验证 macOS 混合取词与语境组合逻辑的桩读取器。"""

    def __init__(
        self,
        text: str,
        *,
        context: str | None = None,
        surrounding: str = "",
    ) -> None:
        """初始化桩读取器。"""
        self._text = text
        self._context = context
        self._surrounding = surrounding
        self.calls: int = 0

    def read_selected_text(self) -> str:
        """记录调用次数并返回预设选中文本。"""
        self.calls += 1
        return self._text

    def read_selection(self) -> SelectionSnapshot:
        """记录调用次数并返回预设选区快照。"""
        self.calls += 1
        return SelectionSnapshot(text=self._text, context_sentence=self._context)

    def read_surrounding_text(self, *, word_radius: int = 45) -> str:
        """返回模拟的局部周边段落。"""
        del word_radius
        return self._surrounding


@unittest.skipUnless(sys.platform == "darwin", "macOS 专属 AX 与 NSPasteboard 混合取词测试")
class TestMacosSelection(unittest.TestCase):
    """验证 macOS 混合取词路由（Preview/Skim PDF vs 普通应用）及读取器健壮性。"""

    def test_hybrid_reader_combines_clipboard_word_and_ax_context_for_preview_pdf(self) -> None:
        """测试 Preview / Skim PDF 窗口走无痕剪贴板精准取词，并组合 AX 周边段落中的 ``[[目标词]]`` 语境。"""
        from backend.desktop.macos.selection import HybridSelectionReader

        ax = _StubReader(
            "broken pdf text",
            surrounding="Many learners feel deep frustration when decoding English spelling.",
        )
        clip = _StubReader("frustration")
        reader = HybridSelectionReader(
            ax,
            clip,
            title_provider=lambda: "Science_of_Reading.pdf - Preview",
        )
        result = reader.read_selection()
        self.assertEqual(result.text, "frustration")
        self.assertEqual(
            result.context_sentence,
            "Many learners feel deep [[frustration]] when decoding English spelling.",
        )
        self.assertEqual(ax.calls, 0)
        self.assertEqual(clip.calls, 1)

    def test_hybrid_reader_prefers_ax_for_normal_apps(self) -> None:
        """测试普通应用优先使用 AX 零剪贴板通道，命中时不触发剪贴板复制。"""
        from backend.desktop.macos.selection import HybridSelectionReader

        ax = _StubReader("remedial", context="We took [[remedial]] action immediately.")
        clip = _StubReader("should-not-call")
        reader = HybridSelectionReader(
            ax,
            clip,
            title_provider=lambda: "README.md - Visual Studio Code",
        )
        result = reader.read_selection()
        self.assertEqual(result.text, "remedial")
        self.assertEqual(result.context_sentence, "We took [[remedial]] action immediately.")
        self.assertEqual(ax.calls, 1)
        self.assertEqual(clip.calls, 0)

    def test_hybrid_reader_falls_back_when_ax_empty(self) -> None:
        """测试普通应用 AX 返回空时自动降级走无痕剪贴板还原通道。"""
        from backend.desktop.macos.selection import HybridSelectionReader

        ax = _StubReader("")
        clip = _StubReader("ubiquitous")
        reader = HybridSelectionReader(
            ax,
            clip,
            title_provider=lambda: "Custom Canvas App",
        )
        self.assertEqual(reader.read_selected_text(), "ubiquitous")
        self.assertEqual(ax.calls, 1)
        self.assertEqual(clip.calls, 1)

    def test_selection_adapter_factory_supports_uia_and_ax_aliases(self) -> None:
        """测试工厂兼容 ``uia``/``ax``/``clipboard``/``hybrid`` 四种配置值。"""
        from backend.desktop.macos.selection import (
            AxSelectionReader,
            ClipboardRestoreSelectionReader,
            HybridSelectionReader,
            create_macos_selection_adapter,
        )

        self.assertIsInstance(create_macos_selection_adapter("uia"), AxSelectionReader)
        self.assertIsInstance(create_macos_selection_adapter("ax"), AxSelectionReader)
        self.assertIsInstance(
            create_macos_selection_adapter("clipboard"),
            ClipboardRestoreSelectionReader,
        )
        self.assertIsInstance(create_macos_selection_adapter("hybrid"), HybridSelectionReader)

    def test_ax_reader_returns_str_without_error_or_modal_prompt(self) -> None:
        """测试静默模式下实机调用 ``AxSelectionReader`` 安全返回字符串且不抛异常。"""
        from backend.desktop.macos.selection import AxSelectionReader

        reader = AxSelectionReader(prompt_permission=False)
        self.assertIsInstance(reader.read_selected_text(), str)

    def test_unpack_cf_range_supports_pyobjc_tuple_and_struct(self) -> None:
        """测试 ``_unpack_cf_range`` 同时兼容 PyObjC 13+ 元组与带 ``location/length`` 属性的对象。"""
        from types import SimpleNamespace
        from backend.desktop.macos.selection import _unpack_cf_range

        self.assertEqual(_unpack_cf_range((12, 8)), (12, 8))
        self.assertEqual(
            _unpack_cf_range(SimpleNamespace(location=20, length=5)),
            (20, 5),
        )
        self.assertIsNone(_unpack_cf_range(None))

    def test_permissions_helper_resolves_real_python_executable(self) -> None:
        """测试权限辅助模块可解析真实 Python 解释器路径并无异常检测信任状态。"""
        from pathlib import Path
        from backend.desktop.macos.permissions import (
            get_resolved_python_executable,
            is_accessibility_trusted,
        )

        exe_path = get_resolved_python_executable()
        self.assertTrue(Path(exe_path).exists())
        self.assertIsInstance(is_accessibility_trusted(prompt_system=False), bool)

    def test_targeted_permission_can_succeed_without_system_wide_access(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock, call, patch

        from backend.desktop.macos.permissions import is_accessibility_trusted

        check_options = Mock(side_effect=lambda options: options["target"] == "com.apple.TextEdit")
        services = SimpleNamespace(
            AXIsProcessTrusted=lambda: True,
            AXIsProcessTrustedWithOptions=check_options,
            kAXTrustedCheckOptionPrompt="prompt",
            kAXTrustedCheckOptionTargetBundleIdentifier="target",
            kAXTrustedCheckTargetAllApplications="*",
        )
        running_application = Mock()
        running_application.runningApplicationWithProcessIdentifier_.return_value.bundleIdentifier.return_value = (
            "com.apple.TextEdit"
        )
        appkit = SimpleNamespace(NSRunningApplication=running_application)

        with patch.dict(sys.modules, {"ApplicationServices": services, "AppKit": appkit}):
            self.assertFalse(is_accessibility_trusted())
            self.assertTrue(is_accessibility_trusted(target_pid=123))

        running_application.runningApplicationWithProcessIdentifier_.assert_called_once_with(123)
        self.assertEqual(
            check_options.call_args_list,
            [
                call({"prompt": False, "target": "*"}),
                call({"prompt": False, "target": "*"}),
                call({"prompt": False, "target": "com.apple.TextEdit"}),
            ],
        )


if __name__ == "__main__":
    unittest.main()
