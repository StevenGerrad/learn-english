"""macOS 桌面适配层：Carbon 全局热键解析器的单元测试。"""

from __future__ import annotations

import sys
import unittest

from backend.common.errors import ConfigError


@unittest.skipUnless(sys.platform == "darwin", "macOS 专属 Carbon 热键适配测试")
class TestMacosHotkey(unittest.TestCase):
    """验证热键字符串到 macOS Carbon 修饰键掩码与 ANSI 虚拟键码的解析逻辑。"""

    def test_parse_hotkey_alt_and_option_aliases(self) -> None:
        """测试标准热键 ``alt+q`` 与 ``option+q`` 均解析为 ``optionKey`` (0x0800) + ``kVK_ANSI_Q`` (0x0C)。"""
        from backend.desktop.macos.hotkey import parse_hotkey

        for key_str in ("alt+q", "option+q", "opt+q"):
            modifiers, vk_code = parse_hotkey(key_str)
            self.assertEqual(modifiers, 1 << 11)
            self.assertEqual(vk_code, 0x0C)

    def test_parse_hotkey_cmd_ctrl_shift_and_function_key(self) -> None:
        """测试多修饰键与功能键组合 ``cmd+shift+f2`` 及 ``ctrl+space`` 的解析。"""
        from backend.desktop.macos.hotkey import parse_hotkey

        modifiers, vk_code = parse_hotkey("cmd+shift+f2")
        self.assertEqual(modifiers, (1 << 8) | (1 << 9))
        self.assertEqual(vk_code, 0x78)

        modifiers2, vk_code2 = parse_hotkey("ctrl+space")
        self.assertEqual(modifiers2, 1 << 12)
        self.assertEqual(vk_code2, 0x31)

    def test_parse_hotkey_rejects_invalid_strings(self) -> None:
        """测试缺少修饰键或包含未知按键时抛出 ``ConfigError``。"""
        from backend.desktop.macos.hotkey import parse_hotkey

        for invalid in ("q", "unknown+q", "option+unknownkey", ""):
            with self.assertRaises(ConfigError):
                parse_hotkey(invalid)

    def test_carbon_framework_loads_cleanly(self) -> None:
        """测试 macOS 系统 Carbon 框架可正常加载并绑定热键 C 函数签名。"""
        from backend.desktop.macos.hotkey import _get_carbon

        lib = _get_carbon()
        self.assertIsNotNone(lib)


if __name__ == "__main__":
    unittest.main()
