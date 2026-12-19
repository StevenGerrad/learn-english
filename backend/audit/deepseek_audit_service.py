"""基于 DeepSeek JSON 模式实现的后台卡片幻觉核验与权威内容补充服务。"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from backend.audit.dto.audit_service_dto import (
    VALID_AUDIT_VERDICTS,
    CardAuditParam,
    CardAuditResult,
)
from backend.common.config import AppConfig
from backend.common.errors import ConfigError, ExternalServiceError
from backend.common.logging import get_logger, new_trace_id
from backend.common.tag_protocol import render_prompt_tag_rules
from backend.grounding.dto.grounding_service_dto import GroundingEvidence

_LOGGER = get_logger(__name__)

#: 匹配模型偶发包裹 JSON 的 Markdown 代码块围栏
_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _build_audit_system_prompt() -> str:
    """构造后台审校专用系统提示词，确保严格输出 JSON 且修订稿遵守统一标签协议。

    :returns: 系统提示词文本。
    """
    return (
        "You are a strict lexicographical fact-checker and English learning editor.\n"
        "You receive:\n"
        "1) A learner's target English word/phrase (and optional surrounding `Context` with `[[target]]`);\n"
        "2) A first-pass learning card (`draft_markdown`);\n"
        "3) Authoritative external dictionary evidence (`dictionary_evidence` from Wiktionary / Merriam-Webster / etc.).\n\n"
        "Your task has TWO strict checks:\n"
        "A. **Hallucination Check** (`verdict = \"hallucination\"`):\n"
        "   Flag ONLY real factual errors proven by the authoritative evidence or standard lexicography:\n"
        "   - Fabricated/false etymology, wrong Latin/Greek/Germanic origin, or false morpheme split "
        "(e.g. inventing a fake Latin root for a Tier-1 Germanic word, or stating wrong root meaning);\n"
        "   - Clearly wrong IPA pronunciation or wrong noun/verb stress pattern;\n"
        "   - Wrong core meaning, wrong part of speech, or misinterpreting `[[target]]` in the given context.\n"
        "   Do NOT flag stylistic preferences or harmless omissions as hallucinations.\n"
        "B. **Valuable Enrichment Check** (`verdict = \"enrichable\"`):\n"
        "   Only if there are NO factual hallucinations, check whether the authoritative evidence contains "
        "genuinely high-value learning insight missing from `draft_markdown` (for example: a real etymology/doublet "
        "connection like `conduct`/`conduit` that unlocks memory, a crucial overlooked sense/stress distinction, "
        "or a key high-frequency usage). If the draft is already accurate and sufficiently helpful, choose `\"verified\"`.\n\n"
        "Return ONLY a valid JSON object with exact keys:\n"
        "{\n"
        '  "verdict": "verified" | "hallucination" | "enrichable",\n'
        '  "summary": "1 concise Chinese sentence (<= 42 chars) summarizing the finding",\n'
        '  "issues": ["concise Chinese factual error item (empty list unless verdict==hallucination)"],\n'
        '  "enrichments": ["concise Chinese valuable addition item (empty list unless verdict==enrichable)"],\n'
        '  "revised_markdown": "complete revised Markdown card (EMPTY string when verdict==verified)"\n'
        "}\n\n"
        "CRITICAL rules when producing `revised_markdown` (for `hallucination` or `enrichable`):\n"
        "- Preserve the exact card structure: TOP SECTION in plain English (Heading `###` with `<speak>` + `<tier level=\"1|2|3\">Tier X</tier>`; "
        "for single words: Core Image, optional In This Context, Word DNA & Evolution with one bullet per morpheme anchor / collocation / family word "
        "and a 2–4 step numbered ordered list `1.` `2.` `3.` for multi-stage Evolution; "
        "for 2–5 word phrases: Whole-Phrase Image, optional In This Context, Key Words Breakdown with one bullet per core content word including `<speak>`, `<tier>`, core image & morpheme/origin cue, "
        "optional 2-step numbered Evolution; and In Action with one bullet per example sentence and 5–7 total `<speak>` tags), followed directly by `---` "
        "and `#### 中文速查` (include **拆词速记** for phrases).\n"
        "- When `dictionary_evidence` contains component-word entries for a multi-word phrase (e.g. both `firm` and `grasp` for `firm grasp`), "
        "verify EVERY component word's IPA, morpheme/etymology, and meaning as one unified audit.\n"
        "- Ground every etymology, IPA, and sense strictly in `dictionary_evidence`.\n\n"
        f"{render_prompt_tag_rules()}"
    )


def _format_evidences_block(evidences: tuple[GroundingEvidence, ...]) -> str:
    """将多渠道权威词典证据拼装为结构化文本块供审校模型比对。

    :param evidences: 权威词典证据元组。
    :returns: 格式化后的多源证据文本。
    """
    blocks: list[str] = []
    for idx, ev in enumerate(evidences, start=1):
        lines = [
            f"### Source {idx}: {ev.source_name} ({ev.transport}) — headword: {ev.headword}"
        ]
        if ev.pronunciations:
            lines.append("Pronunciations: " + ", ".join(ev.pronunciations))
        if ev.etymology:
            lines.append("Etymology: " + ev.etymology)
        if ev.definitions:
            lines.append("Definitions:\n- " + "\n- ".join(ev.definitions))
        elif ev.raw_excerpt:
            lines.append("Excerpt: " + ev.raw_excerpt[:800])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _parse_audit_json(
    raw_content: str,
    *,
    sources_used: tuple[str, ...],
    trace_id: str,
) -> CardAuditResult:
    """解析审校模型返回的 JSON 内容并执行兜底安全校验。

    :param raw_content: 模型原始输出字符串。
    :param sources_used: 本次参与核验的词典来源名称元组。
    :param trace_id: 链路追踪标识。
    :returns: 规范化后的 :class:`CardAuditResult` 实例。
    :raises ExternalServiceError: 当模型输出无法解析为合法 JSON 对象时抛出。
    """
    cleaned = _JSON_FENCE_RE.sub("", raw_content.strip()).strip()
    try:
        data: Any = json.loads(cleaned)
    except ValueError as exc:
        raise ExternalServiceError(f"审校模型返回非合法 JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ExternalServiceError("审校模型返回的 JSON 根节点不是对象。")

    verdict = str(data.get("verdict", "verified")).strip().lower()
    if verdict not in VALID_AUDIT_VERDICTS or verdict == "skipped":
        verdict = "verified"

    summary = str(data.get("summary", "")).strip()
    raw_issues = data.get("issues") or []
    raw_enrichments = data.get("enrichments") or []
    issues = tuple(
        str(item).strip() for item in raw_issues if isinstance(item, str) and item.strip()
    )[:4]
    enrichments = tuple(
        str(item).strip()
        for item in raw_enrichments
        if isinstance(item, str) and item.strip()
    )[:4]
    revised_markdown = str(data.get("revised_markdown", "")).strip()

    # 防御性兜底：若声明需替换或补充但未给出完整修订稿，安全降级为 verified，避免空白覆盖卡片
    if verdict in {"hallucination", "enrichable"} and not revised_markdown:
        _LOGGER.warning("审校裁决为 %s 但 revised_markdown 为空，安全降级为 verified", verdict)
        verdict = "verified"
        issues = ()
        enrichments = ()

    if verdict == "verified":
        revised_markdown = ""
        summary = summary or "已对照权威词典核验通过，未发现明显偏差。"
    elif verdict == "hallucination":
        summary = summary or (issues[0] if issues else "检测到词源或释义与权威词典存在偏差。")
    elif verdict == "enrichable":
        summary = summary or (
            enrichments[0] if enrichments else "权威词典中有可补充的高价值词源或搭配信息。"
        )

    return CardAuditResult(
        verdict=verdict,
        summary=summary,
        issues=issues,
        enrichments=enrichments,
        revised_markdown=revised_markdown,
        sources_used=sources_used,
        trace_id=trace_id,
    )


class DeepSeekCardAuditService:
    """通过 DeepSeek OpenAI 兼容接口执行后台非流式防幻觉核验与内容补充。"""

    def __init__(self, config: AppConfig) -> None:
        """初始化后台审校服务。

        :param config: 应用全局配置对象。
        """
        #: 全局配置对象
        self._config = config
        #: 缓存拼装后的审校系统提示词
        self._system_prompt = _build_audit_system_prompt()

    async def audit(
        self,
        param: CardAuditParam,
        *,
        trace_id: str | None = None,
    ) -> CardAuditResult:
        """对照外部权威词典证据审计首轮学习卡片，输出裁决与可选修订稿。

        :param param: 审校入参（含首轮卡片与多源词典证据）。
        :param trace_id: 链路追踪标识。
        :returns: 结构化 :class:`CardAuditResult` 对象。
        :raises ConfigError: 当大模型 API Key 未配置时抛出。
        :raises ExternalServiceError: 当审校 HTTP 调用超时、状态异常或 JSON 解析失败时抛出。
        """
        param.validate()
        tid = trace_id or new_trace_id()
        api_key = self._config.llm_api_key
        if not api_key:
            raise ConfigError(
                f"未配置 {self._config.llm_api_key_name}，无法执行后台防幻觉核验。"
            )

        sources_used = tuple(dict.fromkeys(ev.source_name for ev in param.evidences))
        user_lines = [
            f"Target text: {param.text.strip()}",
            f"Default accent: {param.accent}",
        ]
        if param.context_sentence and param.context_sentence.strip():
            user_lines.append(f"Context: {param.context_sentence.strip()}")
        user_lines.append("\n--- DRAFT MARKDOWN ---\n" + param.draft_markdown.strip())
        user_lines.append(
            "\n--- AUTHORITATIVE DICTIONARY EVIDENCE ---\n"
            + _format_evidences_block(param.evidences)
        )

        endpoint = f"{self._config.llm.base_url.rstrip('/')}/v1/chat/completions"
        payload = {
            "model": self._config.llm.model,
            "temperature": self._config.grounding.audit_temperature,
            "max_tokens": self._config.grounding.audit_max_tokens,
            "stream": False,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": self._system_prompt},
                {"role": "user", "content": "\n".join(user_lines)},
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        _LOGGER.info(
            "发起后台防幻觉核验: trace=%s, text=%r, sources=%s",
            tid,
            param.text.strip()[:40],
            sources_used,
        )
        try:
            async with httpx.AsyncClient(timeout=self._config.llm.timeout_seconds) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
                if resp.status_code != 200:
                    raise ExternalServiceError(
                        f"后台核验模型返回 HTTP {resp.status_code}: {resp.text[:200]}"
                    )
                body = resp.json()
        except ExternalServiceError:
            raise
        except httpx.TimeoutException as exc:
            raise ExternalServiceError("后台防幻觉核验模型请求超时。") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ExternalServiceError(f"后台防幻觉核验请求失败: {exc}") from exc

        choices = body.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            if isinstance(msg, dict):
                content = str(msg.get("content", ""))

        if not content.strip():
            raise ExternalServiceError("后台防幻觉核验模型返回空响应。")

        result = _parse_audit_json(
            content,
            sources_used=sources_used,
            trace_id=tid,
        )
        if result.revised_markdown:
            _LOGGER.info(
                "后台防幻觉核验完成: trace=%s, verdict=%s, summary=%s\n"
                "--- AUDIT_REVISED_START ---\n%s\n--- AUDIT_REVISED_END ---",
                tid,
                result.verdict,
                result.summary,
                result.revised_markdown,
            )
        else:
            _LOGGER.info(
                "后台防幻觉核验完成: trace=%s, verdict=%s, summary=%s",
                tid,
                result.verdict,
                result.summary,
            )
        return result
