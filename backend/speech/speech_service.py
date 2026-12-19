"""语音合成引擎与服务接口契约定义。"""

from __future__ import annotations

from typing import Protocol

from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult


class SpeechEngine(Protocol):
    """底层语音合成引擎适配器协议。

    用于隔离具体 TTS 实现（如本地 Kokoro-ONNX 与在线 Edge TTS），使服务层
    能够按配置无缝切换或降级。
    """

    @property
    def name(self) -> str:
        """返回当前引擎的唯一标识名称。

        :returns: 引擎名称字符串，例如 ``"kokoro"`` 或 ``"edge"``。
        """
        ...

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """执行单次文本转语音合成。

        :param param: 经过校验的语音合成参数。
        :param trace_id: 链路追踪标识。
        :returns: 包含音频字节流与 MIME 类型的结果对象。
        :raises ExternalServiceError: 当引擎推理失败或网络异常时抛出。
        """
        ...


class SpeechService(Protocol):
    """语音合成服务协议。

    负责参数校验、进程内存 LRU 缓存调度以及主/备引擎降级。
    """

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """将英文单词或例句合成为可播放的音频流。

        :param param: 语音合成请求参数。
        :param trace_id: 调用方透传的链路追踪标识；为 ``None`` 时自动生成。
        :returns: 合成音频结果（包含是否命中内存缓存标记）。
        :raises ValidationError: 当 ``param`` 校验不通过时抛出。
        :raises ExternalServiceError: 当主力引擎与兜底引擎均不可用时抛出。
        """
        ...
