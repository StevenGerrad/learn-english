"""自定义卡片标签协议（``tag_protocol``）的单元测试。"""

from __future__ import annotations

import unittest

from backend.common.tag_protocol import (
    REGISTERED_TAGS,
    SPEAK_ATTR_ACCENT,
    SPEAK_ATTR_TEXT,
    SPEAK_TAG_NAME,
    TIER_ATTR_LEVEL,
    TIER_TAG_NAME,
    VALID_TIER_LEVELS,
    get_supported_tag_names,
    render_prompt_tag_rules,
)


class TestTagProtocol(unittest.TestCase):
    """验证统一标签协议注册表与提示词规则渲染输出。"""

    def test_registered_tags_contains_speak_and_tier_specs(self) -> None:
        """测试 ``<speak>`` 与 ``<tier>`` 标签的必填与可选属性契约保持一致。"""
        self.assertEqual(get_supported_tag_names(), (SPEAK_TAG_NAME, TIER_TAG_NAME))
        self.assertEqual(VALID_TIER_LEVELS, ("1", "2", "3"))

        specs_by_name = {spec.name: spec for spec in REGISTERED_TAGS}
        speak_spec = specs_by_name["speak"]
        self.assertEqual(speak_spec.required_attrs, (SPEAK_ATTR_TEXT,))
        self.assertEqual(speak_spec.optional_attrs, (SPEAK_ATTR_ACCENT,))

        tier_spec = specs_by_name["tier"]
        self.assertEqual(tier_spec.required_attrs, (TIER_ATTR_LEVEL,))
        self.assertEqual(tier_spec.optional_attrs, ())

    def test_render_prompt_tag_rules_includes_tags_and_examples(self) -> None:
        """测试自动渲染的系统提示词片段包含所有注册标签名、属性说明与示例。"""
        rendered = render_prompt_tag_rules()
        self.assertIn("<speak>", rendered)
        self.assertIn('text="remedial"', rendered)
        self.assertIn('accent="us"', rendered)
        self.assertIn("<tier>", rendered)
        self.assertIn('<tier level="2">Tier 2</tier>', rendered)


if __name__ == "__main__":
    unittest.main()
