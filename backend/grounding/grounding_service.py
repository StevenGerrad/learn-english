"""外部权威词典检索服务与多态渠道协议定义。"""

from __future__ import annotations

from typing import Protocol

from backend.grounding.dto.grounding_service_dto import (
    GroundingEvidence,
    GroundingLookupResult,
    GroundingQuery,
    SourceFailure,
)


class GroundingChannel(Protocol):
    """单个外部权威词典渠道的多态适配协议。

    同一词典渠道可同时封装本地离线读取与线上接口兜底逻辑，
    由渠道自身实现「离线优先、异常降级在线」策略。
    """

    @property
    def source_id(self) -> str:
        """返回渠道唯一标识。"""
        ...

    @property
    def source_name(self) -> str:
        """返回渠道展示名称。"""
        ...

    def has_offline_entry(self, term: str) -> bool:
        """快速判断本地离线词典中是否存在指定词条（不触发网络请求）。

        :param term: 待检测的英文词或词组。
        :returns: 命中离线词条返回 ``True``，否则返回 ``False``。
        """
        ...

    async def lookup(
        self,
        term: str,
        *,
        trace_id: str | None = None,
    ) -> tuple[GroundingEvidence | None, list[SourceFailure]]:
        """检索指定英文词或词组的权威词典证据。

        :param term: 已规范化的英文词或词组。
        :param trace_id: 链路追踪标识。
        :returns: ``(命中的证据或 None, 过程中产生的渠道故障列表)``。
        """
        ...


class GroundingService(Protocol):
    """多渠道权威词典聚合检索服务接口。"""

    async def gather(
        self,
        query: GroundingQuery,
        *,
        trace_id: str | None = None,
    ) -> GroundingLookupResult:
        """对划词输入做词组/整句判定，并并发聚合全部已启用权威词典渠道的证据。

        :param query: 权威词典检索入参。
        :param trace_id: 链路追踪标识。
        :returns: 包含范围判定、权威证据与单源故障列表的聚合结果。
        """
        ...
