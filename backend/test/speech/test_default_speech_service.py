"""语音合成服务默认实现（优先级并发、LRU、单词持久化与超时）的单元测试。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import time
import unittest

from backend.common.errors import ExternalServiceError, SpeechTimeoutError
from backend.speech.default_speech_service import DefaultSpeechService
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult
from backend.storage.word_audio_repository import FileWordAudioRepository


class _FakeEngine:
    """用于单元测试的内存假语音引擎，支持记录执行顺序与并发耗时模拟。"""

    def __init__(self, name: str, *, should_fail: bool = False, delay: float = 0.0) -> None:
        """初始化假语音引擎。

        :param name: 引擎名称标识。
        :param should_fail: 为 ``True`` 时模拟引擎抛出 ``ExternalServiceError``。
        :param delay: 可选模拟合成耗时（秒）。
        """
        #: 引擎标识名称
        self._name = name
        #: 是否模拟调用失败
        self._should_fail = should_fail
        #: 模拟推理延迟秒数
        self._delay = delay
        #: 实际被调用的次数统计
        self.calls: int = 0
        #: 实际按序开始合成的文本列表
        self.started_texts: list[str] = []
        #: 保护计数与记录列表的线程锁
        self._lock = threading.Lock()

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
        """模拟执行一次语音合成并记录调用顺序。

        :param param: 语音合成请求参数。
        :param trace_id: 链路追踪标识。
        :returns: 包含固定字节流的合成结果。
        :raises ExternalServiceError: 当 ``should_fail=True`` 时抛出。
        """
        with self._lock:
            self.calls += 1
            self.started_texts.append(param.text.strip())
        if self._delay > 0:
            time.sleep(self._delay)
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
    """验证 ``DefaultSpeechService`` 的分级缓存、优先级排队、超时与代际作废。"""

    def test_lru_cache_hit_and_eviction(self) -> None:
        """测试相同参数命中缓存，且超出容量上限后按 LRU 策略淘汰最旧项。"""
        primary = _FakeEngine("kokoro")
        service = DefaultSpeechService(primary, lru_cache_size=2, max_concurrency=2)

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

    def test_persists_single_word_only_not_sentence(self) -> None:
        """测试单个单词异步落盘并在新服务实例复用，而整句不落盘。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo = FileWordAudioRepository(Path(tmp_dir))
            primary1 = _FakeEngine("kokoro")
            svc1 = DefaultSpeechService(primary1, lru_cache_size=8, word_repository=repo)

            svc1.synthesize(SpeakParam(text="remedial", accent="us"))
            svc1.synthesize(SpeakParam(text="We took remedial action.", accent="us"))
            svc1.wait_idle()

            self.assertIsNotNone(repo.load("remedial", "us"))
            self.assertFalse((Path(tmp_dir) / "words" / "us" / "We took remedial action..wav").exists())

            # 新建服务实例（模拟重启后内存 LRU 为空），单词应直接命中存储层无需再调用引擎
            primary2 = _FakeEngine("kokoro")
            svc2 = DefaultSpeechService(primary2, lru_cache_size=8, word_repository=repo)
            disk_hit = svc2.synthesize(SpeakParam(text="remedial", accent="us"))
            self.assertTrue(disk_hit.cache_hit)
            self.assertEqual(disk_hit.engine, "disk")
            self.assertEqual(primary2.calls, 0)

    def test_single_flight_and_prefetch_order_and_preemption(self) -> None:
        """测试单并发下预热按卡片顺序执行，且用户点击能够插队到后台预热前。"""
        primary = _FakeEngine("kokoro", delay=0.04)
        service = DefaultSpeechService(primary, lru_cache_size=16, max_concurrency=1)

        gen = service.begin_card_generation()
        service.prefetch_async(SpeakParam(text="first"), order=0, generation=gen)
        time.sleep(0.01)
        service.prefetch_async(SpeakParam(text="second"), order=1, generation=gen)
        service.prefetch_async(SpeakParam(text="third"), order=2, generation=gen)

        # 用户主动点击 "urgent" 应插队到 "second"、"third" 之前执行
        res = service.synthesize(SpeakParam(text="urgent"))
        self.assertEqual(res.audio_bytes, b"kokoro:urgent:us")
        service.wait_idle()

        self.assertEqual(primary.started_texts[0], "first")
        self.assertEqual(primary.started_texts[1], "urgent")
        self.assertEqual(primary.started_texts[2:], ["second", "third"])

    def test_stale_generation_prefetches_are_skipped(self) -> None:
        """测试切换到新卡片后，旧卡片仍在排队的预热任务自动作废跳过。"""
        primary = _FakeEngine("kokoro", delay=0.05)
        service = DefaultSpeechService(primary, lru_cache_size=16, max_concurrency=1)

        gen1 = service.begin_card_generation()
        service.prefetch_async(SpeakParam(text="old1"), order=0, generation=gen1)
        time.sleep(0.01)
        service.prefetch_async(SpeakParam(text="old2"), order=1, generation=gen1)

        # 开启新卡片代际，排队中的 old2 应被跳过
        gen2 = service.begin_card_generation()
        service.prefetch_async(SpeakParam(text="new1"), order=0, generation=gen2)
        service.wait_idle()

        self.assertIn("old1", primary.started_texts)
        self.assertIn("new1", primary.started_texts)
        self.assertNotIn("old2", primary.started_texts)

    def test_synthesize_raises_timeout_error_when_exceeding_limit(self) -> None:
        """测试合成耗时超过设定超时阈值时抛出 ``SpeechTimeoutError``。"""
        primary = _FakeEngine("kokoro", delay=0.3)
        service = DefaultSpeechService(
            primary,
            lru_cache_size=8,
            max_concurrency=1,
            request_timeout_seconds=0.08,
        )
        with self.assertRaises(SpeechTimeoutError):
            service.synthesize(SpeakParam(text="slowword"), timeout_seconds=0.08)


if __name__ == "__main__":
    unittest.main()
