"""Windows 全局热键解析器的单元测试。"""

from __future__ import annotations

import unittest

from backend.common.errors import ConfigError
from backend.desktop.hotkey import parse_hotkey


class TestHotkey(unittest.TestCase):
    """验证热键字符串到 Win32 修饰键与虚拟键码的解析逻辑。"""

    def test_parse_hotkey_alt_q(self) -> None:
        """测试标准热键 ``alt+q`` 解析结果包含 ``MOD_ALT`` 与 ``MOD_NOREPEAT``。"""
        modifiers, vk_code = parse_hotkey("alt+q")
        self.assertEqual(modifiers, 0x0001 | 0x4000)
        self.assertEqual(vk_code, ord("Q"))

    def test_parse_hotkey_multi_modifiers_and_function_key(self) -> None:
        """测试多修饰键与功能键组合 ``ctrl+shift+f2`` 的解析。"""
        modifiers, vk_code = parse_hotkey("ctrl+shift+f2")
        self.assertEqual(modifiers, 0x0002 | 0x0004 | 0x4000)
        self.assertEqual(vk_code, 0x71)

    def test_parse_hotkey_rejects_invalid_strings(self) -> None:
        """测试缺少修饰键或未知主键时抛出 ``ConfigError``。"""
        for invalid in ("q", "unknown+q", "alt+unknownkey"):
            with self.assertRaises(ConfigError):
                parse_hotkey(invalid)


if __name__ == "__main__":
    unittest.main()
