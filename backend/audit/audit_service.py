"""后台防幻觉核验与权威内容补充服务的抽象协议定义。"""

from __future__ import annotations

from typing import Protocol

from backend.audit.dto.audit_service_dto import CardAuditParam, CardAuditResult


class CardAuditService(Protocol):
    """对比首轮卡片与外部权威词典证据的审校服务接口。"""

    async def audit(
        self,
        param: CardAuditParam,
        *,
        trace_id: str | None = None,
    ) -> CardAuditResult:
        """执行事实幻觉排查与高价值增量内容评估。

        :param param: 包含原始卡片与权威证据的审校入参。
        :param trace_id: 链路追踪标识。
        :returns: 结构化审校裁决及可选修订版 Markdown 卡片。
        """
        ...
