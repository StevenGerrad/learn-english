"""单词级音频本地持久化存储模块（仅持久化单个英文单词，不存储短语与例句）。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import uuid

#: 单个英文单词匹配正则（允许连字符与撇号，例如 self-control、don't）
_SINGLE_WORD_RE = re.compile(r"^[a-zA-Z]+(?:[-'][a-zA-Z]+)*$")

#: 需要剥离的首尾标点符号
_STRIP_PUNCT = " \t\r\n.,!?;:\"'()[]{}“”‘’"


def extract_persistable_word(text: str) -> str | None:
    """判断文本是否为可持久化的单个英文单词。

    去除首尾空白与常见标点后，仅当文本为单个纯英文单词（不含空格）时返回小写形式；
    短语搭配与完整英文句子一律返回 ``None``，不写入磁盘。

    :param text: 待判断的英文文本。
    :returns: 规范化后的小写单词；不属于单个单词时返回 ``None``。
    """
    cleaned = text.strip(_STRIP_PUNCT)
    if not cleaned or not _SINGLE_WORD_RE.match(cleaned):
        return None
    return cleaned.lower()


def _media_type_to_ext(media_type: str) -> str:
    """根据音频 MIME 类型映射文件扩展名。

    :param media_type: 音频 MIME 类型。
    :returns: 对应的文件扩展名（包含前导点号）。
    """
    return ".wav" if media_type == "audio/wav" else ".mp3"


class WordAudioStore:
    """基于本地文件系统的单词音频持久化仓库。

    存储路径约定为 ``<cache_dir>/words/<accent>/<word>.<ext>``，写入过程采用
    临时文件 + 原子替换，确保并发预热或异常退出时不会留下损坏文件。
    """

    def __init__(self, cache_dir: Path) -> None:
        """初始化单词音频持久化存储。

        :param cache_dir: 音频缓存根目录（例如 ``<project_root>/audio_cache``）。
        """
        #: 单词音频存储根路径
        self._words_root = cache_dir / "words"

    def load(self, word: str, accent: str) -> tuple[bytes, str] | None:
        """从本地磁盘读取已持久化的单词音频。

        优先检查本地神经语音生成的 ``.wav`` 文件，其次检查 ``.mp3`` 文件。

        :param word: 已规范化的小写英文单词。
        :param accent: 口音标识（``us`` 或 ``uk``）。
        :returns: 命中时返回 ``(音频字节流, media_type)``；未命中返回 ``None``。
        """
        accent_dir = self._words_root / accent
        for ext, media_type in ((".wav", "audio/wav"), (".mp3", "audio/mpeg")):
            target = accent_dir / f"{word}{ext}"
            if target.is_file():
                try:
                    data = target.read_bytes()
                    if data:
                        return data, media_type
                except OSError:
                    return None
        return None

    def save(self, word: str, accent: str, audio_bytes: bytes, media_type: str) -> Path:
        """以原子替换方式将单个单词的音频持久化到本地磁盘。

        :param word: 已规范化的小写英文单词。
        :param accent: 口音标识（``us`` 或 ``uk``）。
        :param audio_bytes: 合成得到的音频二进制字节流。
        :param media_type: 音频 MIME 类型。
        :returns: 写入后的目标文件路径。
        """
        ext = _media_type_to_ext(media_type)
        accent_dir = self._words_root / accent
        accent_dir.mkdir(parents=True, exist_ok=True)

        target = accent_dir / f"{word}{ext}"
        tmp_target = accent_dir / f".{word}.{uuid.uuid4().hex[:8]}.tmp"
        tmp_target.write_bytes(audio_bytes)
        os.replace(tmp_target, target)
        return target
