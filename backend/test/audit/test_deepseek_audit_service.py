"""后台防幻觉核验服务（``DeepSeekCardAuditService``）的单元测试。"""

from __future__ import annotations

import json
import unittest

from backend.audit.deepseek_audit_service import _parse_audit_json
from backend.common.errors import ExternalServiceError


class TestDeepSeekAuditService(unittest.TestCase):
    """验证审校模型 JSON 裁决解析、围栏剥离与空修订稿防御降级逻辑。"""

    def test_parse_hallucination_verdict_with_markdown_fence(self) -> None:
        """测试包裹在 Markdown 代码块中的 ``hallucination`` 裁决能正确解析。"""
        raw = "```json\n" + json.dumps(
            {
                "verdict": "hallucination",
                "summary": "原卡片将 conduct 的词根含义误解为建造。",
                "issues": ["duct 表示引导而非建造"],
                "enrichments": [],
                "revised_markdown": '### <speak text="conduct" accent="us">**conduct**</speak>',
            },
            ensure_ascii=False,
        ) + "\n```"
        res = _parse_audit_json(raw, sources_used=("Wiktionary 离线",), trace_id="t-1")
        self.assertEqual(res.verdict, "hallucination")
        self.assertEqual(res.issues, ("duct 表示引导而非建造",))
        self.assertIn("<speak", res.revised_markdown)

    def test_parse_enrichable_verdict(self) -> None:
        """测试无幻觉但有增量补充内容时正确输出 ``enrichable`` 裁决。"""
        raw = json.dumps(
            {
                "verdict": "enrichable",
                "summary": "可补充双生词 conduit 与电学传导核心义项。",
                "issues": [],
                "enrichments": ["补充同源双生词 conduit"],
                "revised_markdown": "### revised card",
            },
            ensure_ascii=False,
        )
        res = _parse_audit_json(raw, sources_used=("Wiktionary 离线", "Merriam-Webster 在线"), trace_id="t-2")
        self.assertEqual(res.verdict, "enrichable")
        self.assertEqual(res.enrichments, ("补充同源双生词 conduit",))
        self.assertEqual(res.revised_markdown, "### revised card")

    def test_empty_revised_markdown_downgrades_to_verified(self) -> None:
        """测试声明需替换但未提供修订正文时安全降级为 ``verified``，防止空白覆盖卡片。"""
        raw = json.dumps(
            {
                "verdict": "hallucination",
                "summary": "发现问题",
                "issues": ["某问题"],
                "enrichments": [],
                "revised_markdown": "   ",
            },
            ensure_ascii=False,
        )
        res = _parse_audit_json(raw, sources_used=("Wiktionary 离线",), trace_id="t-3")
        self.assertEqual(res.verdict, "verified")
        self.assertEqual(res.revised_markdown, "")
        self.assertEqual(res.issues, ())

    def test_invalid_json_raises_external_service_error(self) -> None:
        """测试非合法 JSON 输出抛出 ``ExternalServiceError``。"""
        with self.assertRaises(ExternalServiceError):
            _parse_audit_json("not-json-at-all", sources_used=(), trace_id="t-4")


if __name__ == "__main__":
    unittest.main()
