"""语音合成服务默认实现：支持进程内存 LRU 缓存与主/备引擎降级。"""

from __future__ import annotations

from collections import OrderedDict
import threading

from backend.common.errors import ExternalServiceError
from backend.common.logging import get_logger, reset_trace_id, set_trace_id
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult
from backend.speech.speech_service import SpeechEngine

_LOGGER = get_logger(__name__)


class DefaultSpeechService:
    """语音合成服务默认实现，遵守 :class:`SpeechService` 协议。

    仅在进程内存中维护轻量 LRU 音频缓存，方便用户在同一张卡片中反复点击跟读；
    不落盘、不写入数据库，进程退出后自动释放。
    """

    def __init__(
        self,
        primary_engine: SpeechEngine,
        *,
        fallback_engine: SpeechEngine | None = None,
        lru_cache_size: int = 64,
    ) -> None:
        """初始化语音合成服务。

        :param primary_engine: 首选语音合成引擎（如本地 Kokoro）。
        :param fallback_engine: 主力引擎失败时的兜底引擎（如 Edge TTS），可为 ``None``。
        :param lru_cache_size: 进程内存 LRU 缓存容量上限（``0`` 表示禁用缓存）。
        """
        #: 首选语音合成引擎
        self._primary_engine = primary_engine
        #: 兜底语音合成引擎
        self._fallback_engine = fallback_engine
        #: 内存 LRU 缓存最大条数
        self._lru_cache_size = max(0, lru_cache_size)
        #: 按 (规范化文本, 口音, 语速) 索引的内存 LRU 缓存
        self._cache: OrderedDict[tuple[str, str, float], SpeechAudioResult] = OrderedDict()
        #: 保护 LRU 缓存并发读写的线程锁
        self._lock = threading.Lock()

    def _get_cached(self, key: tuple[str, str, float], trace_id: str) -> SpeechAudioResult | None:
        """尝试从内存 LRU 缓存读取音频结果并刷新访问顺序。

        :param key: 缓存键 ``(text, accent, speed)``。
        :param trace_id: 当前请求链路标识。
        :returns: 命中时返回标记 ``cache_hit=True`` 的副本；未命中返回 ``None``。
        """
        if self._lru_cache_size == 0:
            return None

        with self._lock:
            cached = self._cache.get(key)
            if cached is None:
                return None
            self._cache.move_to_end(key)
            return SpeechAudioResult(
                audio_bytes=cached.audio_bytes,
                media_type=cached.media_type,
                engine=cached.engine,
                cache_hit=True,
                trace_id=trace_id,
            )

    def _put_cached(self, key: tuple[str, str, float], result: SpeechAudioResult) -> None:
        """将合成结果写入内存 LRU 缓存并在超出上限时淘汰最旧条目。

        :param key: 缓存键 ``(text, accent, speed)``。
        :param result: 引擎新合成的音频结果。
        """
        if self._lru_cache_size == 0:
            return

        with self._lock:
            self._cache[key] = result
            self._cache.move_to_end(key)
            while len(self._cache) > self._lru_cache_size:
                self._cache.popitem(last=False)

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """将英文单词或例句合成为可播放的音频流。

        :param param: 语音合成请求参数。
        :param trace_id: 调用方透传的链路追踪标识；为 ``None`` 时自动生成。
        :returns: 合成音频结果（包含实际引擎名与是否命中缓存标记）。
        :raises ValidationError: 当 ``param`` 校验不通过时抛出。
        :raises ExternalServiceError: 当主力引擎与兜底引擎均不可用时抛出。
        """
        param.validate()
        resolved_trace_id, token = set_trace_id(trace_id)
        try:
            normalized_text = param.text.strip()
            cache_key = (normalized_text, param.accent, param.speed)

            cached = self._get_cached(cache_key, resolved_trace_id)
            if cached is not None:
                _LOGGER.info(
                    "语音合成命中内存缓存: engine=%s, accent=%s, text_len=%d",
                    cached.engine,
                    param.accent,
                    len(normalized_text),
                )
                return cached

            try:
                result = self._primary_engine.synthesize(param, trace_id=resolved_trace_id)
            except ExternalServiceError as primary_exc:
                if self._fallback_engine is None:
                    raise
                _LOGGER.warning(
                    "主力语音引擎 %s 不可用（%s），自动降级至 %s",
                    self._primary_engine.name,
                    primary_exc,
                    self._fallback_engine.name,
                )
                result = self._fallback_engine.synthesize(param, trace_id=resolved_trace_id)

            final_result = SpeechAudioResult(
                audio_bytes=result.audio_bytes,
                media_type=result.media_type,
                engine=result.engine,
                cache_hit=False,
                trace_id=resolved_trace_id,
            )
            self._put_cached(cache_key, final_result)
            _LOGGER.info(
                "语音合成完成: engine=%s, accent=%s, bytes=%d",
                final_result.engine,
                param.accent,
                len(final_result.audio_bytes),
            )
            return final_result
        finally:
            reset_trace_id(token)
