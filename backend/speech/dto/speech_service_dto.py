"""语音合成服务的入参与音频输出 DTO 定义。"""

from __future__ import annotations

from dataclasses import dataclass

from backend.common.errors import ValidationError

#: 允许的朗读口音集合
_VALID_ACCENTS = {"us", "uk"}


@dataclass(frozen=True)
class SpeakParam:
    """语音合成请求参数。"""

    #: 需要朗读的标准英文单词或完整英文句子（不可为空白，不可仅传音标）
    text: str
    #: 朗读口音（``us`` 表示美音，``uk`` 表示英音）
    accent: str = "us"
    #: 朗读语速倍率（范围 ``0.5`` ~ ``2.0``，默认 ``1.0``）
    speed: float = 1.0

    def validate(self) -> None:
        """校验语音合成参数是否合法。

        :raises ValidationError: 当 ``text`` 为空白、``accent`` 非法或 ``speed`` 越界时抛出。
        """
        if not self.text or not self.text.strip():
            raise ValidationError("待朗读的英文文本不能为空。")
        if self.accent not in _VALID_ACCENTS:
            raise ValidationError(f"口音参数 accent 必须为 {_VALID_ACCENTS} 之一。")
        if not (0.5 <= self.speed <= 2.0):
            raise ValidationError("语速参数 speed 必须在 0.5 到 2.0 之间。")


@dataclass(frozen=True)
class SpeechAudioResult:
    """语音合成音频输出 DTO。"""

    #: 合成得到的音频二进制字节流
    audio_bytes: bytes
    #: 音频 MIME 类型（例如 ``audio/wav`` 或 ``audio/mpeg``）
    media_type: str
    #: 实际执行合成的引擎名称（例如 ``kokoro`` 或 ``edge``）
    engine: str
    #: 本次结果是否命中进程内存 LRU 缓存
    cache_hit: bool = False
    #: 关联当前请求的链路追踪标识
    trace_id: str = ""
