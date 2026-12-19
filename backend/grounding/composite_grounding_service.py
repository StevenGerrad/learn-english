"""多渠道权威词典并发聚合检索服务实现。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from backend.common.logging import get_logger, new_trace_id
from backend.grounding.dto.grounding_service_dto import (
    GroundingEvidence,
    GroundingLookupResult,
    GroundingQuery,
    SourceFailure,
)
from backend.grounding.grounding_service import GroundingChannel
from backend.grounding.scope_classifier import classify_lookup_scope, normalize_lookup_term

_LOGGER = get_logger(__name__)


class CompositeGroundingService:
    """编排范围判定与全部权威词典渠道并发检索的聚合服务实现。"""

    def __init__(self, channels: Sequence[GroundingChannel]) -> None:
        """初始化多渠道聚合检索服务。

        :param channels: 由配置装配出的词典渠道列表。
        """
        #: 已启用的权威词典渠道元组
        self._channels: tuple[GroundingChannel, ...] = tuple(channels)

    def _has_any_offline_entry(self, term: str) -> bool:
        """使用全部支持离线的渠道做亚毫秒级词条存在探测（供词组/整句分类器使用）。

        :param term: 规范化后的英文短语或单词。
        :returns: 任一离线词典命中即返回 ``True``。
        """
        return any(channel.has_offline_entry(term) for channel in self._channels)

    async def gather(
        self,
        query: GroundingQuery,
        *,
        trace_id: str | None = None,
    ) -> GroundingLookupResult:
        """先判定词汇/词组与整句边界，再并发检索全部已启用权威词典渠道。

        :param query: 外部词典检索入参。
        :param trace_id: 链路追踪标识。
        :returns: 聚合后的范围判定、权威证据与渠道故障列表。
        """
        query.validate()
        tid = trace_id or new_trace_id()

        scope, skip_reason = await asyncio.to_thread(
            classify_lookup_scope,
            query.text,
            has_dictionary_entry=self._has_any_offline_entry,
        )
        if scope == "sentence":
            _LOGGER.info(
                "权威词典检索跳过整句: trace=%s, reason=%s, text=%r",
                tid,
                skip_reason,
                query.text[:60],
            )
            return GroundingLookupResult(
                scope="sentence",
                skip_reason=skip_reason,
                evidences=(),
                failures=(),
                trace_id=tid,
            )

        term = normalize_lookup_term(query.text)
        if not term or not self._channels:
            return GroundingLookupResult(
                scope="lexical",
                skip_reason="未配置可用的外部权威词典渠道" if not self._channels else "查询词规范化后为空",
                evidences=(),
                failures=(),
                trace_id=tid,
            )

        # 所有独立渠道并发执行；双模渠道内部自行保证「离线优先、异常降级在线」
        results = await asyncio.gather(
            *(channel.lookup(term, trace_id=tid) for channel in self._channels),
            return_exceptions=True,
        )

        evidences: list[GroundingEvidence] = []
        failures: list[SourceFailure] = []
        for channel, outcome in zip(self._channels, results, strict=True):
            if isinstance(outcome, BaseException):
                msg = f"{channel.source_name} 检索发生未预期异常: {outcome}"
                _LOGGER.warning("%s (trace=%s)", msg, tid)
                failures.append(
                    SourceFailure(
                        source_id=channel.source_id,
                        source_name=channel.source_name,
                        transport="online",
                        message=msg,
                    )
                )
                continue
            evidence, channel_failures = outcome
            if evidence is not None:
                evidences.append(evidence)
            failures.extend(channel_failures)

        _LOGGER.info(
            "权威词典聚合完成: trace=%s, term=%r, hits=%d, failures=%d",
            tid,
            term,
            len(evidences),
            len(failures),
        )
        return GroundingLookupResult(
            scope="lexical",
            skip_reason=None,
            evidences=tuple(evidences),
            failures=tuple(failures),
            trace_id=tid,
        )
