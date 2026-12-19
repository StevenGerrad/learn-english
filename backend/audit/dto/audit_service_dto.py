"""卡片幻觉核验与权威内容补充服务的数据传输对象（DTO）。"""

from __future__ import annotations

from dataclasses import dataclass

from backend.common.errors import ValidationError
from backend.grounding.dto.grounding_service_dto import GroundingEvidence

#: 合法的核验裁决枚举值
VALID_AUDIT_VERDICTS: tuple[str, ...] = ("verified", "hallucination", "enrichable", "skipped")


@dataclass(frozen=True)
class CardAuditParam:
    """后台卡片核验服务入参对象。"""

    #: 用户选中的原始英文单词或词组
    text: str
    #: 第一阶段流式生成的原始 Markdown 学习卡片正文
    draft_markdown: str
    #: 多渠道聚合检索得到的权威词典证据元组
    evidences: tuple[GroundingEvidence, ...]
    #: 选中词所在的上下文原句（可选）
    context_sentence: str | None = None
    #: 卡片默认朗读口音（``us`` 或 ``uk``）
    accent: str = "us"

    def validate(self) -> None:
        """校验审校入参完整性。

        :raises ValidationError: 当查询词、待审校卡片正文或权威证据为空时抛出。
        """
        if not self.text or not self.text.strip():
            raise ValidationError("核验查询词不能为空。")
        if not self.draft_markdown or not self.draft_markdown.strip():
            raise ValidationError("待核验的卡片正文不能为空。")
        if not self.evidences:
            raise ValidationError("缺少外部权威词典证据，无法执行幻觉核验。")


@dataclass(frozen=True)
class CardAuditResult:
    """后台幻觉核验与内容补充的结构化输出对象。"""

    #: 审校裁决：``verified``=准确完整 | ``hallucination``=存在事实幻觉 | ``enrichable``=无幻觉但有高价值补充 | ``skipped``=跳过
    verdict: str
    #: 面向前端底栏与提示条的一句话精简中文结论
    summary: str
    #: 捕获到的具体幻觉或事实错误条目列表（仅 ``hallucination`` 时非空）
    issues: tuple[str, ...]
    #: 建议补充的权威高价值信息条目列表（仅 ``enrichable`` 时非空）
    enrichments: tuple[str, ...]
    #: 修正或补充后的完整 Markdown 学习卡片（``verified`` / ``skipped`` 时为空字符串）
    revised_markdown: str
    #: 本次实际参与交叉核验的权威词典来源名称列表
    sources_used: tuple[str, ...]
    #: 关联本次核验请求的链路追踪标识
    trace_id: str
