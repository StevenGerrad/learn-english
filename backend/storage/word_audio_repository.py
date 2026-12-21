"""存储层：单词音频持久化仓储协议与本地原子文件实现。"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Protocol
import uuid


@dataclass(frozen=True)
class StoredWordAudio:
    """持久化在存储层中的单词音频实体。"""

    #: 已规范化的小写英文单词
    word: str
    #: 口音标识（``us`` 或 ``uk``）
    accent: str
    #: 音频二进制字节流
    audio_bytes: bytes
    #: 音频 MIME 类型（如 ``audio/wav`` 或 ``audio/mpeg``）
    media_type: str


class WordAudioRepository(Protocol):
    """单词音频持久化仓储协议。"""

    def load(self, word: str, accent: str) -> StoredWordAudio | None:
        """按单词与口音查询已持久化的音频实体。

        :param word: 已规范化的小写英文单词。
        :param accent: 口音标识（``us`` 或 ``uk``）。
        :returns: 命中返回 :class:`StoredWordAudio`，未命中返回 ``None``。
        """
        ...

    def save(self, word: str, accent: str, audio_bytes: bytes, media_type: str) -> Path:
        """持久化保存单个单词的音频数据。

        :param word: 已规范化的小写英文单词。
        :param accent: 口音标识（``us`` 或 ``uk``）。
        :param audio_bytes: 音频二进制字节流。
        :param media_type: 音频 MIME 类型。
        :returns: 实际落盘的文件路径。
        """
        ...


def _media_type_to_ext(media_type: str) -> str:
    """根据音频 MIME 类型映射文件扩展名。

    :param media_type: 音频 MIME 类型。
    :returns: 含前导点号的文件扩展名。
    """
    return ".wav" if media_type == "audio/wav" else ".mp3"


class FileWordAudioRepository:
    """基于本地文件系统的单词音频原子读写仓储实现。

    存储布局为 ``<cache_dir>/words/<accent>/<word>.<ext>``，写入时先落临时文件
    再通过 ``os.replace`` 原子替换，防止并发写入或进程中断产生半截损坏文件。
    """

    def __init__(self, cache_dir: Path) -> None:
        """初始化本地文件单词音频仓储。

        :param cache_dir: 音频缓存根目录（例如 ``<project_root>/audio_cache``）。
        """
        #: 单词音频存储根目录
        self._words_root = cache_dir / "words"

    def load(self, word: str, accent: str) -> StoredWordAudio | None:
        """从本地磁盘读取已持久化的单词音频实体。

        优先匹配本地神经语音的 ``.wav`` 文件，其次兼容 ``.mp3`` 文件。

        :param word: 已规范化的小写英文单词。
        :param accent: 口音标识（``us`` 或 ``uk``）。
        :returns: 命中返回 :class:`StoredWordAudio`；未命中或文件为空返回 ``None``。
        """
        accent_dir = self._words_root / accent
        for ext, media_type in ((".wav", "audio/wav"), (".mp3", "audio/mpeg")):
            target = accent_dir / f"{word}{ext}"
            if target.is_file():
                try:
                    data = target.read_bytes()
                    if data:
                        return StoredWordAudio(
                            word=word,
                            accent=accent,
                            audio_bytes=data,
                            media_type=media_type,
                        )
                except OSError:
                    return None
        return None

    def save(self, word: str, accent: str, audio_bytes: bytes, media_type: str) -> Path:
        """以临时文件 + 原子替换方式将单词音频持久化到本地磁盘。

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
