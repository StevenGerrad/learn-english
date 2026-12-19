"""语音合成服务默认实现（LRU 缓存与主/备降级）的单元测试。"""

from __future__ import annotations

import unittest

from backend.common.errors import ExternalServiceError
from backend.speech.default_speech_service import DefaultSpeechService
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult


class _FakeEngine:
    """用于单元测试的内存假语音引擎。"""

    def __init__(self, name: str, *, should_fail: bool = False) -> None:
        """初始化假语音引擎。

        :param name: 引擎名称标识。
        :param should_fail: 为 ``True`` 时模拟引擎抛出 ``ExternalServiceError``。
        """
        #: 引擎标识名称
        self._name = name
        #: 是否模拟调用失败
        self._should_fail = should_fail
        #: 实际被调用的次数统计
        self.calls: int = 0

    @property
    def name(self) -> str:
        """返回引擎名称。

        :returns: 引擎名称字符串。
        """
        return self._name

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """模拟执行一次语音合成并递增调用计数。

        :param param: 语音合成请求参数。
        :param trace_id: 链路追踪标识。
        :returns: 包含固定字节流的合成结果。
        :raises ExternalServiceError: 当 ``should_fail=True`` 时抛出。
        """
        self.calls += 1
        if self._should_fail:
            raise ExternalServiceError(f"{self._name} unavailable")
        return SpeechAudioResult(
            audio_bytes=f"{self._name}:{param.text}:{param.accent}".encode("utf-8"),
            media_type="audio/wav",
            engine=self._name,
            cache_hit=False,
            trace_id=trace_id or "",
        )


class TestDefaultSpeechService(unittest.TestCase):
    """验证 ``DefaultSpeechService`` 的 LRU 缓存命中、淘汰与自动降级。"""

    def test_lru_cache_hit_and_eviction(self) -> None:
        """测试相同参数命中缓存，且超出容量上限后按 LRU 策略淘汰最旧项。"""
        primary = _FakeEngine("kokoro")
        service = DefaultSpeechService(primary, lru_cache_size=2)

        first = service.synthesize(SpeakParam(text="remedial", accent="us"))
        second = service.synthesize(SpeakParam(text="remedial", accent="us"))
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)
        self.assertEqual(primary.calls, 1)

        # 插入两条新词条以淘汰最早缓存的 "remedial"
        service.synthesize(SpeakParam(text="remedy", accent="us"))
        service.synthesize(SpeakParam(text="medical", accent="us"))
        third = service.synthesize(SpeakParam(text="remedial", accent="us"))
        self.assertFalse(third.cache_hit)
        self.assertEqual(primary.calls, 4)

    def test_fallback_when_primary_engine_fails(self) -> None:
        """测试主力引擎失败时自动降级至兜底引擎。"""
        primary = _FakeEngine("kokoro", should_fail=True)
        fallback = _FakeEngine("edge", should_fail=False)
        service = DefaultSpeechService(primary, fallback_engine=fallback, lru_cache_size=8)

        result = service.synthesize(SpeakParam(text="remedial", accent="uk"))
        self.assertEqual(result.engine, "edge")
        self.assertFalse(result.cache_hit)
        self.assertEqual(primary.calls, 1)
        self.assertEqual(fallback.calls, 1)


if __name__ == "__main__":
    unittest.main()
