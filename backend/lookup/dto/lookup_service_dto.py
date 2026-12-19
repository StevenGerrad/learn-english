"""划词解析服务的入参与流式输出 DTO 定义。"""

from __future__ import annotations

from dataclasses import dataclass

from backend.common.errors import ValidationError

#: 允许的默认口音提示集合
_VALID_ACCENTS = {"us", "uk"}


@dataclass(frozen=True)
class LookupParam:
    """划词解析请求参数。"""

    #: 用户选中的英文单词、短语或句子（去除首尾空白后不能为空）
    text: str
    #: 选中文本所在的上下文原句（可选，有助于大模型消歧）
    context_sentence: str | None = None
    #: 来源提示，例如当前阅读的书名或网页标题（可选）
    source_hint: str | None = None
    #: 期望 ``<speak>`` 标签使用的默认口音（``us`` 或 ``uk``）
    accent: str = "us"

    def validate(self) -> None:
        """校验划词解析请求参数是否合法。

        :raises ValidationError: 当 ``text`` 为空白或 ``accent`` 非法时抛出。
        """
        if not self.text or not self.text.strip():
            raise ValidationError("待解析的英文文本不能为空。")
        if self.accent not in _VALID_ACCENTS:
            raise ValidationError(f"口音参数 accent 必须为 {_VALID_ACCENTS} 之一。")


@dataclass(frozen=True)
class LookupChunkResult:
    """划词解析流式输出分片结果。"""

    #: 本次流式增量输出的 Markdown / ``<speak>`` 文本片段
    delta: str
    #: 是否为本次流式响应的结束标记分片
    done: bool = False
    #: 关联当前请求的链路追踪标识
    trace_id: str = ""
