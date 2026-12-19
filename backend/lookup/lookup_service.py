"""划词解析服务接口契约定义。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from backend.lookup.dto.lookup_service_dto import LookupChunkResult, LookupParam


class LookupService(Protocol):
    """划词解析服务协议。

    负责接收用户选中的英文文本与上下文，并以流式方式输出包含 Markdown 与
    ``<speak>`` 标签的学习卡片分片。
    """

    def stream_lookup(
        self,
        param: LookupParam,
        *,
        trace_id: str | None = None,
    ) -> AsyncIterator[LookupChunkResult]:
        """流式生成划词学习卡片内容。

        :param param: 划词解析业务参数。
        :param trace_id: 调用方透传的链路追踪标识；为 ``None`` 时由服务自动生成。
        :returns: 异步迭代器，按顺序产出 :class:`LookupChunkResult` 分片，末尾分片 ``done=True``。
        :raises ValidationError: 当 ``param`` 校验不通过时抛出。
        :raises ExternalServiceError: 当上游大模型调用超时或返回异常时抛出。
        """
        ...
