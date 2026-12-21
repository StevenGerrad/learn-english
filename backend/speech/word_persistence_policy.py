"""语音服务层：单词音频持久化准入业务策略（仅允许持久化单个英文单词，排除短语与整句）。"""

from __future__ import annotations

import re

#: 单个英文单词匹配正则（允许内部连字符与撇号，例如 self-control、don't）
_SINGLE_WORD_RE = re.compile(r"^[a-zA-Z]+(?:[-'][a-zA-Z]+)*$")

#: 需要剥离的首尾标点符号
_STRIP_PUNCT = " \t\r\n.,!?;:\"'()[]{}“”‘’"


def extract_persistable_word(text: str) -> str | None:
    """判断文本是否为允许落盘持久化的单个英文单词。

    去除首尾空白与常见标点后，仅当文本为单个纯英文单词（不含空格）时返回小写形式；
    短语搭配与完整英文句子一律返回 ``None``，仅走进程内存 LRU 缓存而不写入存储层。

    :param text: 待判断的英文朗读文本。
    :returns: 规范化后的小写单词；不属于单个单词时返回 ``None``。
    """
    cleaned = text.strip(_STRIP_PUNCT)
    if not cleaned or not _SINGLE_WORD_RE.match(cleaned):
        return None
    return cleaned.lower()
