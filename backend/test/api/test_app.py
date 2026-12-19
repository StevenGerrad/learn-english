"""FastAPI 接入层路由（健康检查、SSE 查词流、TTS 音频流）的单元测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.common.config import (
    AppConfig,
    DesktopConfig,
    LlmConfig,
    ServerConfig,
    SpeechConfig,
)
from backend.common.errors import ConfigError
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
        yield LookupChunkResult(delta=f"### {param.text}", done=False, trace_id=tid)
        yield LookupChunkResult(delta="", done=True, trace_id=tid)


class _MockSpeechService:
    """用于 API 测试的 Mock 语音服务。"""

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """校验参数并返回模拟音频字节流。

        :param param: 语音合成参数。
        :param trace_id: 链路追踪标识。
        :returns: 模拟音频结果。
        """
        param.validate()
        return SpeechAudioResult(
            audio_bytes=b"FAKE_MP3_BYTES",
            media_type="audio/mpeg",
            engine="edge",
            cache_hit=True,
            trace_id=trace_id or "mock-trace",
        )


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
        self.assertEqual(cfg_resp.json()["hotkey"], "alt+q")

    def test_lookup_stream_sse_events(self) -> None:
        """测试 ``/api/lookup/stream`` 输出标准 ``chunk`` 与 ``done`` SSE 事件。"""
        app = create_app(
            _make_app_config(),
            lookup_service=_MockLookupService(),
            speech_service=_MockSpeechService(),
        )
        client = TestClient(app)

        resp = client.post("/api/lookup/stream", json={"text": "remedial", "accent": "us"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("event: chunk", resp.text)
        self.assertIn("### remedial", resp.text)
        self.assertIn("event: done", resp.text)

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


if __name__ == "__main__":
    unittest.main()
