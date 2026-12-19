"""基于 Microsoft Edge 在线神经语音的兜底合成引擎。"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import edge_tts

from backend.common.errors import ExternalServiceError
from backend.common.logging import get_logger
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult

_LOGGER = get_logger(__name__)

#: 口音到 Edge TTS 神经语音音色标识的映射
_ACCENT_VOICE_MAP = {
    "us": "en-US-AriaNeural",
    "uk": "en-GB-SoniaNeural",
}


def format_rate_delta(speed: float) -> str:
    """将语速倍率转换为 Edge TTS 所需的百分比偏移字符串。

    :param speed: 语速倍率（例如 ``1.0``、``1.2``、``0.8``）。
    :returns: 形如 ``"+0%"``、``"+20%"`` 或 ``"-20%"`` 的速率参数。
    """
    delta_percent = round((speed - 1.0) * 100)
    sign = "+" if delta_percent >= 0 else ""
    return f"{sign}{delta_percent}%"


async def _collect_edge_audio(text: str, voice: str, rate: str) -> bytes:
    """异步调用 ``edge_tts.Communicate`` 并拼接完整 MP3 音频流。

    :param text: 待朗读的标准英文文本。
    :param voice: Edge TTS 音色标识。
    :param rate: 百分比格式语速参数。
    :returns: 合成得到的 MP3 音频字节流。
    """
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    chunks: list[bytes] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(bytes(chunk["data"]))
    return b"".join(chunks)


class EdgeSpeechEngine:
    """Edge TTS 语音合成引擎适配器，实现 :class:`SpeechEngine` 协议。"""

    @property
    def name(self) -> str:
        """返回引擎名称标识。

        :returns: 固定返回 ``"edge"``。
        """
        return "edge"

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """调用 Edge TTS 将英文文本合成为 MP3 音频。

        :param param: 经过校验的语音合成请求参数。
        :param trace_id: 链路追踪标识。
        :returns: 包含 MP3 字节流与 ``audio/mpeg`` 类型的结果对象。
        :raises ExternalServiceError: 当网络请求失败或返回空音频时抛出。
        """
        voice = _ACCENT_VOICE_MAP.get(param.accent, "en-US-AriaNeural")
        rate = format_rate_delta(param.speed)
        clean_text = param.text.strip()

        try:
            # 若当前线程已有运行中的事件循环，则转交独立线程执行 asyncio.run
            try:
                asyncio.get_running_loop()
                has_running_loop = True
            except RuntimeError:
                has_running_loop = False

            if has_running_loop:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    audio_bytes = pool.submit(
                        asyncio.run,
                        _collect_edge_audio(clean_text, voice, rate),
                    ).result()
            else:
                audio_bytes = asyncio.run(_collect_edge_audio(clean_text, voice, rate))
        except Exception as exc:
            _LOGGER.error("Edge TTS 合成请求失败: %s", exc)
            raise ExternalServiceError(f"Edge TTS 合成失败: {exc}") from exc

        if not audio_bytes:
            raise ExternalServiceError("Edge TTS 未返回任何有效音频数据。")

        return SpeechAudioResult(
            audio_bytes=audio_bytes,
            media_type="audio/mpeg",
            engine=self.name,
            cache_hit=False,
            trace_id=trace_id or "",
        )
