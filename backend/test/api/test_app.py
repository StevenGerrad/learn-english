"""FastAPI 接入层路由（健康检查、SSE 查词流、TTS 音频流）的单元测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.audit.dto.audit_service_dto import CardAuditParam, CardAuditResult
from backend.common.config import (
    AppConfig,
    DesktopConfig,
    LlmConfig,
    ServerConfig,
    SpeechConfig,
    default_hotkey_for_platform,
    format_hotkey_label,
)
from backend.common.errors import ConfigError, SpeechTimeoutError
from backend.grounding.dto.grounding_service_dto import (
    GroundingEvidence,
    GroundingLookupResult,
    GroundingQuery,
    SourceFailure,
)
from backend.lookup.dto.lookup_service_dto import LookupChunkResult, LookupParam
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult


class _MockLookupService:
    """用于 API 测试的 Mock 划词服务。"""

    def __init__(self, *, fail_with_config: bool = False) -> None:
        """初始化 Mock 划词服务。

        :param fail_with_config: 为 ``True`` 时模拟缺少 API Key 的异常分支。
        """
        #: 是否模拟配置缺失异常
        self._fail_with_config = fail_with_config

    async def stream_lookup(
        self,
        param: LookupParam,
        *,
        trace_id: str | None = None,
    ) -> AsyncIterator[LookupChunkResult]:
        """按固定分片产出模拟的 Markdown + ``<speak>`` 响应。

        :param param: 划词请求参数。
        :param trace_id: 链路追踪标识。
        :returns: 异步分片迭代器。
        :raises ConfigError: 当 ``fail_with_config=True`` 时抛出。
        """
        param.validate()
        if self._fail_with_config:
            raise ConfigError("未配置 DEEPSEEK_API_KEY")
        tid = trace_id or "mock-trace"
        yield LookupChunkResult(
            delta=f'### <speak text="{param.text}" accent="us">{param.text}</speak>',
            done=False,
            trace_id=tid,
        )
        yield LookupChunkResult(delta="", done=True, trace_id=tid)


class _MockSpeechService:
    """用于 API 测试的 Mock 语音服务。"""

    def __init__(self, *, fail_timeout: bool = False) -> None:
        """初始化记录预热请求的 Mock 语音服务。

        :param fail_timeout: 为 ``True`` 时模拟合成超时抛出 ``SpeechTimeoutError``。
        """
        #: 是否模拟超时
        self._fail_timeout = fail_timeout
        #: 卡片代际计数器
        self._gen = 0
        #: 被后台预热接口调用过的参数列表
        self.prefetched: list[tuple[SpeakParam, int]] = []

    def begin_card_generation(self) -> int:
        """递增并返回新的卡片代际编号。

        :returns: 新的卡片代际编号。
        """
        self._gen += 1
        return self._gen

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> SpeechAudioResult:
        """校验参数并返回模拟音频字节流。

        :param param: 语音合成参数。
        :param trace_id: 链路追踪标识。
        :param timeout_seconds: 超时时间（秒）。
        :returns: 模拟音频结果。
        :raises SpeechTimeoutError: 当 ``fail_timeout=True`` 时抛出。
        """
        param.validate()
        if self._fail_timeout:
            raise SpeechTimeoutError("读音生成超时（超过 3 秒），请稍后重试。")
        return SpeechAudioResult(
            audio_bytes=b"FAKE_MP3_BYTES",
            media_type="audio/mpeg",
            engine="edge",
            cache_hit=True,
            trace_id=trace_id or "mock-trace",
        )

    def prefetch_async(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
        order: int = 0,
        generation: int | None = None,
    ) -> None:
        """记录流式阶段触发的预热请求与出现顺序。

        :param param: 语音合成参数。
        :param trace_id: 链路追踪标识。
        :param order: 卡片中出现次序。
        :param generation: 卡片代际编号。
        """
        self.prefetched.append((param, order))


def _make_app_config() -> AppConfig:
    """构造测试用全局配置对象。

    :returns: 测试用 :class:`AppConfig` 实例。
    """
    return AppConfig(
        project_root=Path("."),
        llm=LlmConfig(),
        speech=SpeechConfig(),
        desktop=DesktopConfig(),
        server=ServerConfig(),
        secrets={"DEEPSEEK_API_KEY": "sk-test"},
    )


class TestApiApp(unittest.TestCase):
    """验证 FastAPI 路由状态码、SSE 帧格式与音频响应头。"""

    def test_health_and_config_endpoints(self) -> None:
        """测试 ``/api/health`` 与 ``/api/config`` 返回预期字段。"""
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=_MockSpeechService(),
        )
        client = TestClient(app)

        health_resp = client.get("/api/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.json()["status"], "ok")
        self.assertTrue(health_resp.json()["api_key_configured"])

        cfg_resp = client.get("/api/config")
        self.assertEqual(cfg_resp.status_code, 200)
        expected_hotkey = default_hotkey_for_platform()
        self.assertEqual(cfg_resp.json()["hotkey"], expected_hotkey)
        self.assertEqual(cfg_resp.json()["hotkey_label"], format_hotkey_label(expected_hotkey))
        self.assertTrue(cfg_resp.json()["accessibility_trusted"])
        self.assertTrue(cfg_resp.json()["hotkey_active"])
        self.assertEqual(cfg_resp.json()["supported_tags"], ["speak", "tier"])
        self.assertTrue(cfg_resp.json()["grounding_enabled"])
        self.assertEqual(cfg_resp.json()["hallucination_countdown_seconds"], 5)

    def test_lookup_stream_sse_events(self) -> None:
        """测试 ``/api/lookup/stream`` 输出标准 ``chunk`` 与 ``done`` SSE 事件，并触发音频预热。"""
        mock_speech = _MockSpeechService()
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=mock_speech,
        )
        client = TestClient(app)

        resp = client.post("/api/lookup/stream", json={"text": "remedial", "accent": "us"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("event: chunk", resp.text)
        self.assertIn("remedial", resp.text)
        self.assertIn("event: done", resp.text)
        self.assertEqual(len(mock_speech.prefetched), 1)
        self.assertEqual(mock_speech.prefetched[0][0].text, "remedial")
        self.assertEqual(mock_speech.prefetched[0][1], 0)

    def test_lookup_stream_emits_error_event_on_missing_key(self) -> None:
        """测试配置缺失时流式接口返回 ``event: error`` 事件。"""
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(fail_with_config=True),
            speech_service=_MockSpeechService(),
        )
        client = TestClient(app)

        resp = client.post("/api/lookup/stream", json={"text": "remedial"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("event: error", resp.text)
        self.assertIn("DEEPSEEK_API_KEY", resp.text)

    def test_speech_endpoint_returns_audio_and_headers(self) -> None:
        """测试 ``/api/speech`` 返回音频内容及缓存/引擎响应头。"""
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=_MockSpeechService(),
        )
        client = TestClient(app)

        resp = client.post("/api/speech", json={"text": "remedial", "accent": "us"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"FAKE_MP3_BYTES")
        self.assertEqual(resp.headers.get("X-Speech-Engine"), "edge")
        self.assertEqual(resp.headers.get("X-Cache-Hit"), "true")

    def test_speech_endpoint_returns_504_on_timeout(self) -> None:
        """测试语音合成超过 3 秒超时返回 HTTP 504。"""
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=_MockSpeechService(fail_timeout=True),
        )
        client = TestClient(app)

        resp = client.post("/api/speech", json={"text": "remedial", "accent": "us"})
        self.assertEqual(resp.status_code, 504)
        self.assertIn("超时", resp.json()["detail"])

    def test_lookup_audit_sse_emits_warning_progress_result_and_prefetches(self) -> None:
        """测试 ``/api/lookup/audit`` 推送进度、单源告警、幻觉裁决，并预热修订稿中的新音频。"""

        class _MockGrounding:
            """返回单源证据与单源告警的 Mock 检索服务。"""

            async def gather(
                self,
                query: GroundingQuery,
                *,
                trace_id: str | None = None,
            ) -> GroundingLookupResult:
                """返回模拟的权威词典证据与在线告警。"""
                return GroundingLookupResult(
                    scope="lexical",
                    skip_reason=None,
                    evidences=(
                        GroundingEvidence(
                            source_id="wiktionary",
                            source_name="Wiktionary 离线",
                            transport="offline",
                            headword="conduct",
                            pronunciations=("/ˈkɑndʌkt/",),
                            etymology="Latin conduco",
                            definitions=("To lead or direct.",),
                            raw_excerpt="conduct",
                        ),
                    ),
                    failures=(
                        SourceFailure(
                            source_id="freedictionaryapi",
                            source_name="FreeDictionaryAPI",
                            transport="online",
                            message="接口超时",
                        ),
                    ),
                    trace_id=trace_id or "t-audit",
                )

        class _MockAudit:
            """返回幻觉修正裁决的 Mock 审校服务。"""

            async def audit(
                self,
                param: CardAuditParam,
                *,
                trace_id: str | None = None,
            ) -> CardAuditResult:
                """返回模拟的 ``hallucination`` 裁决与修订版卡片。"""
                return CardAuditResult(
                    verdict="hallucination",
                    summary="修正了词源解释偏差。",
                    issues=("词根含义有误",),
                    enrichments=(),
                    revised_markdown='### <speak text="conduit" accent="us">**conduit**</speak>',
                    sources_used=("Wiktionary 离线",),
                    trace_id=trace_id or "t-audit",
                )

        mock_speech = _MockSpeechService()
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=mock_speech,
            grounding_service=_MockGrounding(),
            audit_service=_MockAudit(),
        )
        client = TestClient(app)

        resp = client.post(
            "/api/lookup/audit",
            json={"text": "conduct", "draft_markdown": "### draft", "accent": "us"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("event: progress", resp.text)
        self.assertIn("event: warning", resp.text)
        self.assertIn("FreeDictionaryAPI", resp.text)
        self.assertIn("event: result", resp.text)
        self.assertIn('"verdict": "hallucination"', resp.text)
        self.assertTrue(any(p.text == "conduit" for p, _ in mock_speech.prefetched))

    def test_lookup_audit_skips_sentence_and_errors_when_all_sources_fail(self) -> None:
        """测试整句输入返回 ``skipped``，以及全部外部源故障时推送 ``error`` 事件。"""

        class _SentenceGrounding:
            """模拟整句跳过结果。"""

            async def gather(
                self,
                query: GroundingQuery,
                *,
                trace_id: str | None = None,
            ) -> GroundingLookupResult:
                """返回 ``sentence`` 范围跳过结果。"""
                return GroundingLookupResult(
                    scope="sentence",
                    skip_reason="检测到无标点主谓整句，跳过词典词条核验",
                    evidences=(),
                    failures=(),
                    trace_id=trace_id or "t-sent",
                )

        class _AllFailGrounding:
            """模拟全部外部词典不可用。"""

            async def gather(
                self,
                query: GroundingQuery,
                *,
                trace_id: str | None = None,
            ) -> GroundingLookupResult:
                """返回零证据且包含失败记录。"""
                return GroundingLookupResult(
                    scope="lexical",
                    skip_reason=None,
                    evidences=(),
                    failures=(
                        SourceFailure(
                            source_id="wiktionary",
                            source_name="Wiktionary",
                            transport="online",
                            message="连接超时",
                        ),
                    ),
                    trace_id=trace_id or "t-fail",
                )

        app_sent = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=_MockSpeechService(),
            grounding_service=_SentenceGrounding(),
        )
        resp_sent = TestClient(app_sent).post(
            "/api/lookup/audit",
            json={"text": "We need to conduct a review", "draft_markdown": "### draft"},
        )
        self.assertEqual(resp_sent.status_code, 200)
        self.assertIn('"verdict": "skipped"', resp_sent.text)

        app_fail = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=_MockSpeechService(),
            grounding_service=_AllFailGrounding(),
        )
        resp_fail = TestClient(app_fail).post(
            "/api/lookup/audit",
            json={"text": "conduct", "draft_markdown": "### draft"},
        )
        self.assertEqual(resp_fail.status_code, 200)
        self.assertIn("event: warning", resp_fail.text)
        self.assertIn("event: error", resp_fail.text)


if __name__ == "__main__":
    unittest.main()
