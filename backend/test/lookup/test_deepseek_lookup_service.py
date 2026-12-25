"""DeepSeek 流式划词解析服务的单元测试。"""

from __future__ import annotations

from pathlib import Path
import unittest

import httpx

from backend.common.config import (
    AppConfig,
    DesktopConfig,
    LlmConfig,
    ServerConfig,
    SpeechConfig,
)
from backend.common.errors import ConfigError, ExternalServiceError
from backend.lookup.deepseek_lookup_service import (
    DeepSeekLookupService,
    OpenAICompatLookupService,
    _build_user_prompt,
)
from backend.lookup.dto.lookup_service_dto import LookupParam


def _make_config(*, api_key: str = "sk-test-key") -> AppConfig:
    """构造测试用聚合配置对象。

    :param api_key: 测试注入的 DeepSeek API 密钥。
    :returns: 测试用 :class:`AppConfig` 实例。
    """
    return AppConfig(
        project_root=Path("."),
        llm=LlmConfig(),
        speech=SpeechConfig(),
        desktop=DesktopConfig(),
        server=ServerConfig(),
        secrets={"DEEPSEEK_API_KEY": api_key} if api_key else {},
    )


class TestDeepSeekLookupService(unittest.IsolatedAsyncioTestCase):
    """验证 ``DeepSeekLookupService`` 的 SSE 流式解析与错误处理。"""

    async def test_stream_lookup_yields_chunks_and_done(self) -> None:
        """测试正常 SSE 流式响应按序产出增量文本与结束标记。"""
        sse_body = (
            'data: {"choices":[{"delta":{"content":"### <speak text=\\"remedial\\">"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"remedial</speak>"}}]}\n\n'
            "data: [DONE]\n\n"
        )

        def handler(_request: httpx.Request) -> httpx.Response:
            """返回模拟的 DeepSeek SSE 流式响应。

            :param _request: 拦截到的 HTTP 请求对象。
            :returns: 包含两段文本分片与 ``[DONE]`` 的 200 响应。
            """
            return httpx.Response(200, text=sse_body)

        service = DeepSeekLookupService(
            _make_config(),
            transport=httpx.MockTransport(handler),
        )
        chunks = [
            chunk
            async for chunk in service.stream_lookup(
                LookupParam(text="remedial", accent="us"),
                trace_id="trace-test-1",
            )
        ]

        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].delta, '### <speak text="remedial">')
        self.assertFalse(chunks[0].done)
        self.assertEqual(chunks[1].delta, "remedial</speak>")
        self.assertTrue(chunks[2].done)
        self.assertEqual(chunks[2].trace_id, "trace-test-1")

    async def test_stream_lookup_requires_api_key(self) -> None:
        """测试未配置 API Key 时立即抛出 ``ConfigError``。"""
        service = DeepSeekLookupService(_make_config(api_key=""))
        with self.assertRaises(ConfigError):
            async for _ in service.stream_lookup(LookupParam(text="remedial")):
                pass

    async def test_stream_lookup_raises_on_http_error(self) -> None:
        """测试上游返回 401 状态码时转换为 ``ExternalServiceError``。"""

        def handler(_request: httpx.Request) -> httpx.Response:
            """返回模拟的 401 未授权响应。

            :param _request: 拦截到的 HTTP 请求对象。
            :returns: HTTP 401 响应。
            """
            return httpx.Response(401, text='{"error":"invalid key"}')

        service = DeepSeekLookupService(
            _make_config(),
            transport=httpx.MockTransport(handler),
        )
        with self.assertRaises(ExternalServiceError):
            async for _ in service.stream_lookup(LookupParam(text="remedial")):
                pass

    def test_build_user_prompt_includes_marked_context(self) -> None:
        """测试存在同段前后语境时用户提示词包含 ``[[目标词]]`` 语境与来源提示。"""
        prompt = _build_user_prompt(
            LookupParam(
                text="frustration",
                context_sentence="Learners feel [[frustration]] with silent letters.",
                source_hint="Logic_of_English.pdf",
                accent="us",
            )
        )
        self.assertIn("Target selection: frustration", prompt)
        self.assertIn("[[frustration]]", prompt)
        self.assertIn("Logic_of_English.pdf", prompt)

    async def test_stream_lookup_merges_extra_body_and_resolves_v1_url(self) -> None:
        """测试 ``/v1`` 基础地址不会重复拼接，且 ``extra_body`` 正确透传而不覆盖核心字段。"""
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            import json as _json

            captured["url"] = str(request.url)
            captured["body"] = _json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
            )

        cfg = AppConfig(
            project_root=Path("."),
            llm=LlmConfig(
                provider="tokenhub",
                base_url="https://tokenhub.tencentmaas.com/v1",
                model="hy4-flash",
                api_key_env="TOKENHUB_API_KEY",
                extra_body={"reasoning_effort": "no_think", "model": "should-not-override"},
            ),
            speech=SpeechConfig(),
            desktop=DesktopConfig(),
            server=ServerConfig(),
            secrets={"TOKENHUB_API_KEY": "th-test-key"},
        )
        service = OpenAICompatLookupService(cfg, transport=httpx.MockTransport(handler))
        chunks = [c async for c in service.stream_lookup(LookupParam(text="conduct"))]
        self.assertEqual(chunks[-1].done, True)
        self.assertEqual(captured["url"], "https://tokenhub.tencentmaas.com/v1/chat/completions")
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(body["model"], "hy4-flash")
        self.assertEqual(body["reasoning_effort"], "no_think")


if __name__ == "__main__":
    unittest.main()
