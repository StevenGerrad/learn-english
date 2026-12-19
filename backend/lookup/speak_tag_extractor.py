"""流式输出中自定义标签的增量提取器，用于后台并发预热音频。"""

from __future__ import annotations

import html
import re

from backend.common.tag_protocol import (
    SPEAK_ATTR_ACCENT,
    SPEAK_ATTR_TEXT,
    SPEAK_TAG_NAME,
    VALID_ACCENTS,
)

#: 匹配完整闭合的 <speak ...>...</speak> 标签（标签名来自 tag_protocol 单一事实来源）
_SPEAK_TAG_RE = re.compile(
    rf"<{re.escape(SPEAK_TAG_NAME)}\b([^>]*)>.*?</{re.escape(SPEAK_TAG_NAME)}>",
    re.IGNORECASE | re.DOTALL,
)

#: 匹配标签属性 key="value" 或 key='value'
_ATTR_RE = re.compile(r"""(\w+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _parse_speak_attrs(attr_str: str, default_accent: str) -> tuple[str, str] | None:
    """从 ``<speak ...>`` 属性串中提取标准英文文本与口音标识。

    :param attr_str: 标签起始括号内的属性字符串。
    :param default_accent: 未显式指定 ``accent`` 属性时使用的默认口音。
    :returns: ``(text, accent)`` 二元组；缺少有效 ``text`` 属性时返回 ``None``。
    """
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(attr_str):
        key = match.group(1).lower()
        val = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        attrs[key] = html.unescape(val).strip()

    text = attrs.get(SPEAK_ATTR_TEXT, "")
    if not text:
        return None

    raw_accent = attrs.get(SPEAK_ATTR_ACCENT, default_accent).lower()
    accent = raw_accent if raw_accent in VALID_ACCENTS else default_accent
    return text, accent


class SpeakTagExtractor:
    """有状态的流式标签扫描器，在卡片生成过程中实时提取已闭合的 ``<speak>`` 条目。"""

    def __init__(self) -> None:
        """初始化流式标签扫描器状态。"""
        #: 尚未匹配闭合的尾部文本缓冲区
        self._buffer: str = ""
        #: 当前卡片内已经触发过预热的 (text, accent) 集合
        self._seen: set[tuple[str, str]] = set()
        #: 未闭合标签前缀检测串
        self._open_prefix = f"<{SPEAK_TAG_NAME.lower()}"

    def feed(self, delta: str, *, default_accent: str = "us") -> list[tuple[str, str]]:
        """喂入一段流式增量文本并返回新发现的待预热音频条目列表。

        :param delta: 本次流式增量的 Markdown 文本分片。
        :param default_accent: 标签未指定口音时的默认口音。
        :returns: 本次新闭合且未重复的 ``(text, accent)`` 列表。
        """
        if not delta:
            return []

        self._buffer += delta
        discovered: list[tuple[str, str]] = []
        last_end = 0

        for match in _SPEAK_TAG_RE.finditer(self._buffer):
            last_end = match.end()
            parsed = _parse_speak_attrs(match.group(1), default_accent)
            if parsed is not None and parsed not in self._seen:
                self._seen.add(parsed)
                discovered.append(parsed)

        # 截掉已完整消费的前缀，仅保留可能跨分片的未闭合尾部
        if last_end > 0:
            self._buffer = self._buffer[last_end:]
        elif self._open_prefix not in self._buffer.lower() and len(self._buffer) > 256:
            # 普通 Markdown 段落无需无限累积，保留末尾少量字符防止标签跨分片边界
            self._buffer = self._buffer[-16:]

        return discovered
