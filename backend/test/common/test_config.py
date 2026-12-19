"""配置与密钥加载模块的单元测试。"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.common.config import load_app_config, load_vocab_keys
from backend.common.errors import ConfigError


class TestConfig(unittest.TestCase):
    """验证 ``vocab_key`` 解析、配置优先级与参数边界校验。"""

    def test_load_vocab_keys_parses_comments_and_quotes(self) -> None:
        """测试忽略空行与注释，并正确剥离成对引号。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            key_file = Path(tmp_dir) / "vocab_key"
            key_file.write_text(
                "# 密钥注释\n\nDEEPSEEK_API_KEY='sk-test-123'\nOTHER_KEY=\"val-456\"\n",
                encoding="utf-8",
            )
            keys = load_vocab_keys(key_file)
            self.assertEqual(keys["DEEPSEEK_API_KEY"], "sk-test-123")
            self.assertEqual(keys["OTHER_KEY"], "val-456")

    def test_load_vocab_keys_raises_on_malformed_line(self) -> None:
        """测试缺少等号分隔符时抛出 ``ConfigError``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            key_file = Path(tmp_dir) / "vocab_key"
            key_file.write_text("INVALID_LINE_WITHOUT_EQUALS\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_vocab_keys(key_file)

    def test_load_app_config_priority_and_fallback(self) -> None:
        """测试 ``config.toml`` 优先于 ``config.example.toml``，且 ``vocab_key`` 优先于环境变量。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "config.example.toml").write_text(
                "[server]\nport = 18000\n",
                encoding="utf-8",
            )
            (root / "config.toml").write_text(
                "[server]\nport = 19000\n[speech]\ndefault_accent = 'uk'\n",
                encoding="utf-8",
            )
            (root / "vocab_key").write_text(
                "DEEPSEEK_API_KEY=sk-from-file\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-from-env"}, clear=False):
                cfg = load_app_config(root, require_api_key=True)

            self.assertEqual(cfg.server.port, 19000)
            self.assertEqual(cfg.speech.default_accent, "uk")
            self.assertEqual(cfg.deepseek_api_key, "sk-from-file")

    def test_load_app_config_uses_defaults_when_no_files(self) -> None:
        """测试无任何配置文件时使用内置默认值，且可选密钥允许为空。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}, clear=False):
                cfg = load_app_config(Path(tmp_dir), require_api_key=False)
            self.assertEqual(cfg.llm.model, "deepseek-chat")
            self.assertEqual(cfg.server.port, 18765)
            self.assertEqual(cfg.deepseek_api_key, "")

    def test_load_app_config_raises_when_api_key_required_and_missing(self) -> None:
        """测试 ``require_api_key=True`` 且未配置密钥时抛出 ``ConfigError``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}, clear=False):
                with self.assertRaises(ConfigError):
                    load_app_config(Path(tmp_dir), require_api_key=True)

    def test_load_app_config_raises_on_invalid_ranges(self) -> None:
        """测试端口、口音与语速越界时抛出 ``ConfigError``。"""
        invalid_toml_cases = [
            "[server]\nport = 70000\n",
            "[speech]\ndefault_accent = 'au'\n",
            "[speech]\ndefault_speed = 3.0\n",
        ]
        for content in invalid_toml_cases:
            with tempfile.TemporaryDirectory() as tmp_dir:
                root = Path(tmp_dir)
                (root / "config.toml").write_text(content, encoding="utf-8")
                with self.assertRaises(ConfigError):
                    load_app_config(root)


if __name__ == "__main__":
    unittest.main()
