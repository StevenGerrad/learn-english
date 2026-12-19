"""权威外部词典证据检索服务的数据传输对象（DTO）。"""

from __future__ import annotations

from dataclasses import dataclass

from backend.common.errors import ValidationError


@dataclass(frozen=True)
class GroundingQuery:
    """外部权威词典检索入参对象。"""

    #: 用户选中的英文单词、词组或待判定的文本
    text: str
    #: 选中文本所在的上下文语境（可选，用于辅助判定）
    context_sentence: str | None = None

    def validate(self) -> None:
        """校验检索入参合法性。

        :raises ValidationError: 当检索文本为空白字符串时抛出。
        """
        if not self.text or not self.text.strip():
            raise ValidationError("词典检索文本不能为空。")


@dataclass(frozen=True)
class GroundingEvidence:
    """来自单个权威词典渠道的结构化核验证据。"""

    #: 渠道唯一标识（对应 ``grounding_sources.toml`` 中的 ``id``）
    source_id: str
    #: 渠道展示名称（例如 ``Wiktionary``、``Merriam-Webster``）
    source_name: str
    #: 本次命中采用的传输模式（``offline`` 或 ``online``）
    transport: str
    #: 词典实际命中的标准词头（例如 ``conducted`` 经词形还原后命中 ``conduct``）
    headword: str
    #: 提取出的标准音标列表（如 RP / US IPA）
    pronunciations: tuple[str, ...]
    #: 提取出的权威词源说明文本（无词源字段时为空字符串）
    etymology: str
    #: 提取出的核心英文释义条目列表
    definitions: tuple[str, ...]
    #: 供审校大模型阅读的精简纯文本摘要片段
    raw_excerpt: str


@dataclass(frozen=True)
class SourceFailure:
    """单个外部词典渠道在检索过程中发生的失败记录。"""

    #: 发生错误的渠道唯一标识
    source_id: str
    #: 发生错误的渠道展示名称
    source_name: str
    #: 发生错误时所在的传输阶段（``offline`` 或 ``online``）
    transport: str
    #: 面向日志与前端报错飘条的可读失败原因
    message: str


@dataclass(frozen=True)
class GroundingLookupResult:
    """多渠道权威词典并发检索的聚合输出对象。"""

    #: 工程化范围判定结果（``lexical``=词/词组 | ``sentence``=完整句子）
    scope: str
    #: 跳过词典核验的原因说明（正常检索时为 ``None``）
    skip_reason: str | None
    #: 所有健康渠道返回的权威证据元组
    evidences: tuple[GroundingEvidence, ...]
    #: 所有渠道在离线或在线阶段出现的失败记录元组
    failures: tuple[SourceFailure, ...]
    #: 关联本次核验请求的链路追踪标识
    trace_id: str
