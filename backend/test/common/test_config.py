"""配置与多密钥 ``.env`` 加载模块的单元测试。"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.common.config import (
    DEFAULT_AUDIT_SYSTEM_PROMPT,
    DEFAULT_SYSTEM_PROMPT,
    format_hotkey_label,
    load_app_config,
    load_env_file,
    load_vocab_keys,
    resolve_chat_completions_url,
)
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

    def test_default_and_example_prompts_include_tier_anchors_and_evolution(self) -> None:
        """测试公开提示词目录 ``prompts/*.md`` 加载的首轮卡片与后台审校提示词均完整注入标签协议。"""
        project_root = Path(__file__).resolve().parents[3]
        cfg = load_app_config(project_root, require_api_key=False)
        for prompt in (DEFAULT_SYSTEM_PROMPT, cfg.llm.system_prompt):
            self.assertIn("<tier", prompt)
            self.assertIn("<speak", prompt)
            self.assertIn("Morpheme Anchors", prompt)
            self.assertIn("Evolution", prompt)
            self.assertIn("中文速查", prompt)

        for audit_prompt in (DEFAULT_AUDIT_SYSTEM_PROMPT, cfg.grounding.audit_system_prompt):
            self.assertIn("hallucination", audit_prompt)
            self.assertIn("revised_markdown", audit_prompt)
            self.assertIn("<tier", audit_prompt)

    def test_custom_prompt_file_and_missing_prompt_file_error(self) -> None:
        """测试自定义 ``prompts/`` 文件可正常加载并注入标签规则，且路径不存在时报错。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            prompts_dir = root / "prompts"
            prompts_dir.mkdir()
            (prompts_dir / "custom_stage2.md").write_text(
                "Custom Stage 2 Coach\n\n{{TAG_PROTOCOL_RULES}}",
                encoding="utf-8",
            )
            (root / "config.toml").write_text(
                "[llm]\nprompt_file = 'prompts/custom_stage2.md'\n",
                encoding="utf-8",
            )
            cfg = load_app_config(root, require_api_key=False)
            self.assertIn("Custom Stage 2 Coach", cfg.llm.system_prompt)
            self.assertIn("<speak", cfg.llm.system_prompt)

            (root / "config.toml").write_text(
                "[llm]\nprompt_file = 'prompts/not_found.md'\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_app_config(root, require_api_key=False)

    def test_platform_isolated_desktop_hotkeys_and_label_formatting(self) -> None:
        """测试 ``[desktop.windows]`` 与 ``[desktop.macos]`` 平台热键隔离、旧配置兼容与可读标签格式化。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "config.toml").write_text(
                (
                    "[desktop]\n"
                    "window_width = 640\n"
                    "[desktop.windows]\n"
                    "hotkey = 'alt+q'\n"
                    "[desktop.macos]\n"
                    "hotkey = 'option+q'\n"
                ),
                encoding="utf-8",
            )
            win_cfg = load_app_config(root, platform_key="win32")
            mac_cfg = load_app_config(root, platform_key="darwin")
            self.assertEqual(win_cfg.desktop.hotkey, "alt+q")
            self.assertEqual(win_cfg.desktop.formatted_hotkey(platform_key="win32"), "Alt + Q")
            self.assertEqual(mac_cfg.desktop.hotkey, "option+q")
            self.assertEqual(mac_cfg.desktop.formatted_hotkey(platform_key="darwin"), "Option + Q")

            # 验证多键及跨平台别名的人性化展示格式化
            self.assertEqual(
                format_hotkey_label("cmd+shift+space", platform_key="darwin"),
                "Command + Shift + Space",
            )
            self.assertEqual(
                format_hotkey_label("ctrl+shift+f2", platform_key="win32"),
                "Ctrl + Shift + F2",
            )

            # 向后兼容旧版顶层 [desktop].hotkey
            (root / "config.toml").write_text(
                "[desktop]\nhotkey = 'ctrl+e'\n",
                encoding="utf-8",
            )
            legacy_mac = load_app_config(root, platform_key="darwin")
            self.assertEqual(legacy_mac.desktop.hotkey, "ctrl+e")
            self.assertEqual(
                legacy_mac.desktop.formatted_hotkey(platform_key="darwin"),
                "Control + E",
            )

    def test_engineering_and_business_grounding_configs_are_separated(self) -> None:
        """测试工程配置 ``config.toml``、公开业务渠道 ``grounding_sources.toml`` 与 ``.env`` 离线文件路径彻底分离。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "config.toml").write_text(
                (
                    "[grounding]\n"
                    "enabled = true\n"
                    "sources_file = 'grounding_sources.toml'\n"
                    "timeout_seconds = 8.0\n"
                    "hallucination_countdown_seconds = 5\n"
                ),
                encoding="utf-8",
            )
            (root / "grounding_sources.toml").write_text(
                (
                    "[[sources]]\n"
                    "id = 'wiktionary'\n"
                    "name = 'Wiktionary'\n"
                    "provider = 'wiktionary'\n"
                    "offline_path_env = 'WIKTIONARY_OFFLINE_PATH'\n"
                    "online_url = 'https://en.wiktionary.org/w/api.php'\n"
                ),
                encoding="utf-8",
            )
            (root / ".env").write_text(
                "WIKTIONARY_OFFLINE_PATH=F:\\dicts\\en-en\\en-en.ifo\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"WIKTIONARY_OFFLINE_PATH": ""}, clear=False):
                cfg = load_app_config(root, require_api_key=False)
                self.assertEqual(cfg.grounding.timeout_seconds, 8.0)
                self.assertEqual(len(cfg.grounding_sources), 1)
                src = cfg.grounding_sources[0]
                self.assertEqual(src.offline_path_env, "WIKTIONARY_OFFLINE_PATH")
                self.assertEqual(
                    cfg.get_secret(src.offline_path_env),
                    r"F:\dicts\en-en\en-en.ifo",
                )

    def test_grounding_config_rejects_duplicate_source_id(self) -> None:
        """测试业务数据源配置文件中出现重复渠道 id 时抛出 ``ConfigError``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "grounding_sources.toml").write_text(
                (
                    "[[sources]]\nid = 'dup'\nprovider = 'wiktionary'\n"
                    "[[sources]]\nid = 'dup'\nprovider = 'freedictionaryapi'\n"
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_app_config(root, require_api_key=False)

    def test_resolve_chat_completions_url_handles_variants(self) -> None:
        """测试 OpenAI 兼容接口路径拼接兼容根路径、``/v1`` 路径及完整端点路径。"""
        self.assertEqual(
            resolve_chat_completions_url("https://api.deepseek.com"),
            "https://api.deepseek.com/chat/completions",
        )
        self.assertEqual(
            resolve_chat_completions_url("https://tokenhub.tencentmaas.com/v1/"),
            "https://tokenhub.tencentmaas.com/v1/chat/completions",
        )
        self.assertEqual(
            resolve_chat_completions_url("https://example.com/v1/chat/completions"),
            "https://example.com/v1/chat/completions",
        )
        with self.assertRaises(ConfigError):
            resolve_chat_completions_url("   ")

    def test_multi_provider_llm_switching_extra_body_and_env_override(self) -> None:
        """测试 ``[llm.providers.*]`` 多供应商切换、``extra_body`` 解析及 ``LLM_PROVIDER`` 覆盖。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "config.toml").write_text(
                (
                    "[llm]\n"
                    "provider = 'deepseek'\n"
                    "[llm.providers.deepseek]\n"
                    "base_url = 'https://api.deepseek.com'\n"
                    "model = 'deepseek-chat'\n"
                    "api_key_env = 'DEEPSEEK_API_KEY'\n"
                    "[llm.providers.tokenhub]\n"
                    "base_url = 'https://tokenhub.tencentmaas.com/v1'\n"
                    "model = 'hy4-flash'\n"
                    "api_key_env = 'TOKENHUB_API_KEY'\n"
                    "supports_json_mode = false\n"
                    "extra_body = { reasoning_effort = 'no_think' }\n"
                ),
                encoding="utf-8",
            )
            (root / ".env").write_text(
                "DEEPSEEK_API_KEY=ds-secret\nTOKENHUB_API_KEY=th-secret\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"LLM_PROVIDER": "", "DEEPSEEK_API_KEY": "", "TOKENHUB_API_KEY": ""}, clear=False):
                ds_cfg = load_app_config(root, require_api_key=True)
                self.assertEqual(ds_cfg.llm.provider, "deepseek")
                self.assertEqual(ds_cfg.llm.model, "deepseek-chat")
                self.assertEqual(ds_cfg.llm.extra_body, {})
                self.assertTrue(ds_cfg.llm.supports_json_mode)
                self.assertEqual(ds_cfg.llm_api_key, "ds-secret")
                self.assertEqual(set(ds_cfg.llm.providers.keys()), {"deepseek", "tokenhub"})

            with patch.dict(os.environ, {"LLM_PROVIDER": "tokenhub", "TOKENHUB_API_KEY": ""}, clear=False):
                th_cfg = load_app_config(root, require_api_key=True)
                self.assertEqual(th_cfg.llm.provider, "tokenhub")
                self.assertEqual(th_cfg.llm.base_url, "https://tokenhub.tencentmaas.com/v1")
                self.assertEqual(th_cfg.llm.model, "hy4-flash")
                self.assertEqual(th_cfg.llm.extra_body, {"reasoning_effort": "no_think"})
                self.assertFalse(th_cfg.llm.supports_json_mode)
                self.assertEqual(th_cfg.llm_api_key_name, "TOKENHUB_API_KEY")
                self.assertEqual(th_cfg.llm_api_key, "th-secret")

            with patch.dict(os.environ, {"LLM_PROVIDER": "unknown"}, clear=False):
                with self.assertRaises(ConfigError):
                    load_app_config(root, require_api_key=False)


if __name__ == "__main__":
    unittest.main()
