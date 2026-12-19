"""配置与多密钥 ``.env`` 加载模块的单元测试。"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.common.config import load_app_config, load_env_file, load_vocab_keys
from backend.common.errors import ConfigError


class TestConfig(unittest.TestCase):
    """验证 ``.env`` 解析、多密钥按提供方路由、配置优先级与参数边界校验。"""

    def test_load_env_file_parses_bom_comments_quotes_and_equals(self) -> None:
        """测试兼容 UTF-8 BOM、注释、成对引号以及值中含等号的情况。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_file = Path(tmp_dir) / ".env"
            env_file.write_bytes(
                (
                    "\ufeff# 多密钥注释\n\n"
                    "DEEPSEEK_API_KEY='sk-ds-123'\n"
                    'OPENAI_API_KEY="sk-oai=456"\n'
                ).encode("utf-8")
            )
            keys = load_env_file(env_file)
            self.assertEqual(keys["DEEPSEEK_API_KEY"], "sk-ds-123")
            self.assertEqual(keys["OPENAI_API_KEY"], "sk-oai=456")
            self.assertEqual(load_vocab_keys(env_file)["DEEPSEEK_API_KEY"], "sk-ds-123")

    def test_load_env_file_raises_on_malformed_line(self) -> None:
        """测试缺少等号分隔符时抛出 ``ConfigError``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_file = Path(tmp_dir) / ".env"
            env_file.write_text("INVALID_LINE_WITHOUT_EQUALS\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_env_file(env_file)

    def test_load_app_config_priority_and_multi_keys(self) -> None:
        """测试非空环境变量优先于 ``.env``，``.env`` 优先于 ``vocab_key``，并支持多提供方切换。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "config.example.toml").write_text(
                "[server]\nport = 18000\n",
                encoding="utf-8",
            )
            (root / "config.toml").write_text(
                "[llm]\nprovider = 'openai'\n[server]\nport = 19000\n",
                encoding="utf-8",
            )
            (root / "vocab_key").write_text(
                "DEEPSEEK_API_KEY=sk-from-vocab-key\nOPENAI_API_KEY=sk-oai-old\n",
                encoding="utf-8",
            )
            (root / ".env").write_text(
                "DEEPSEEK_API_KEY=sk-from-dotenv\nOPENAI_API_KEY=sk-oai-dotenv\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False):
                cfg = load_app_config(root, require_api_key=True)
                self.assertEqual(cfg.server.port, 19000)
                self.assertEqual(cfg.llm_api_key_name, "OPENAI_API_KEY")
                self.assertEqual(cfg.llm_api_key, "sk-oai-dotenv")
                self.assertEqual(cfg.get_secret("DEEPSEEK_API_KEY"), "sk-from-dotenv")

            # 非空环境变量优先级最高
            with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-oai-env"}, clear=False):
                cfg_env = load_app_config(root, require_api_key=True)
                self.assertEqual(cfg_env.llm_api_key, "sk-oai-env")

    def test_load_app_config_uses_defaults_when_no_files(self) -> None:
        """测试无任何配置文件时使用内置默认值，且可选密钥允许为空。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}, clear=False):
                cfg = load_app_config(Path(tmp_dir), require_api_key=False)
            self.assertEqual(cfg.llm.model, "deepseek-chat")
            self.assertEqual(cfg.server.port, 18765)
            self.assertEqual(cfg.llm_api_key, "")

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
