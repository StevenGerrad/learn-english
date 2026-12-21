"""Windows 桌面适配层：全局热键解析器的单元测试。"""

from __future__ import annotations

import sys
import unittest

from backend.common.errors import ConfigError


@unittest.skipUnless(sys.platform == "win32", "Windows 专属 Win32 热键适配测试")
class TestWindowsHotkey(unittest.TestCase):
    """验证热键字符串到 Win32 修饰键与虚拟键码的解析逻辑。"""

    def test_parse_hotkey_alt_and_option_alias(self) -> None:
        """测试标准热键 ``alt+q`` 与跨平台别名 ``option+q`` 均包含 ``MOD_ALT | MOD_NOREPEAT``。"""
        from backend.desktop.windows.hotkey import parse_hotkey

        for key_str in ("alt+q", "option+q"):
            modifiers, vk_code = parse_hotkey(key_str)
            self.assertEqual(modifiers, 0x0001 | 0x4000)
            self.assertEqual(vk_code, ord("Q"))

    def test_parse_hotkey_multi_modifiers_and_function_key(self) -> None:
        """测试多修饰键与功能键组合 ``ctrl+shift+f2`` 的解析。"""
        from backend.desktop.windows.hotkey import parse_hotkey

        modifiers, vk_code = parse_hotkey("ctrl+shift+f2")
        self.assertEqual(modifiers, 0x0002 | 0x0004 | 0x4000)
        self.assertEqual(vk_code, 0x71)

    def test_parse_hotkey_rejects_invalid_strings(self) -> None:
        """测试缺少修饰键或未知主键时抛出 ``ConfigError``。"""
        from backend.desktop.windows.hotkey import parse_hotkey

        for invalid in ("q", "unknown+q", "alt+unknownkey"):
            with self.assertRaises(ConfigError):
                parse_hotkey(invalid)


if __name__ == "__main__":
    unittest.main()
