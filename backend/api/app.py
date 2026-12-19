"""FastAPI 接入层应用工厂：提供 SSE 流式查词、TTS 音频流与静态前端托管。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.api.schemas import (
    FrontendConfigResponse,
    HealthResponse,
    LookupRequest,
    SpeakRequest,
)
from backend.common.config import AppConfig
from backend.common.errors import ConfigError, ExternalServiceError, ValidationError
from backend.common.logging import get_logger, new_trace_id
from backend.lookup.deepseek_lookup_service import DeepSeekLookupService
from backend.lookup.dto.lookup_service_dto import LookupParam
from backend.lookup.lookup_service import LookupService
from backend.speech.default_speech_service import DefaultSpeechService
from backend.speech.dto.speech_service_dto import SpeakParam
from backend.speech.edge_engine import EdgeSpeechEngine
from backend.speech.kokoro_engine import KokoroSpeechEngine
from backend.speech.speech_service import SpeechEngine, SpeechService

_LOGGER = get_logger(__name__)


def _create_engine_by_name(name: str, config: AppConfig) -> SpeechEngine:
    """根据配置中的引擎名称构建对应的语音引擎实例。

    :param name: 引擎标识（``kokoro`` 或 ``edge``）。
    :param config: 应用全局配置对象。
    :returns: 实现 :class:`SpeechEngine` 协议的引擎实例。
    """
    normalized = name.strip().lower()
    if normalized == "kokoro":
        model_dir = config.project_root / config.speech.model_dir
        return KokoroSpeechEngine(model_dir=model_dir)
    return EdgeSpeechEngine()


def build_default_speech_service(config: AppConfig) -> SpeechService:
    """按配置组装带有内存 LRU 缓存与主/备降级的语音合成服务。

    :param config: 应用全局配置对象。
    :returns: 可直接使用的 :class:`SpeechService` 实例。
    """
    primary = _create_engine_by_name(config.speech.engine, config)
    fallback_name = config.speech.fallback_engine.strip().lower()
    fallback = (
        _create_engine_by_name(fallback_name, config)
        if fallback_name and fallback_name != primary.name
        else None
    )
    return DefaultSpeechService(
        primary_engine=primary,
        fallback_engine=fallback,
        lru_cache_size=config.speech.lru_cache_size,
    )


def _format_sse_event(event_name: str, payload: dict[str, object]) -> str:
    """将事件名与载荷字典编码为标准 SSE 文本帧。

    :param event_name: SSE 事件名称（例如 ``chunk``、``done``、``error``）。
    :param payload: 需要序列化为 JSON 的事件数据字典。
    :returns: 符合 ``text/event-stream`` 规范的帧字符串。
    """
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(
    config: AppConfig,
    *,
    lookup_service: LookupService | None = None,
    speech_service: SpeechService | None = None,
) -> FastAPI:
    """构建并配置 FastAPI 应用实例。

    支持通过参数注入 Mock 服务实例以方便集成测试；未传入时自动装配默认实现。

    :param config: 应用全局配置对象。
    :param lookup_service: 可选自定义划词解析服务实现。
    :param speech_service: 可选自定义语音合成服务实现。
    :returns: 完成路由注册与静态资源挂载的 :class:`FastAPI` 实例。
    """
    resolved_lookup: LookupService = lookup_service or DeepSeekLookupService(config)
    resolved_speech: SpeechService = speech_service or build_default_speech_service(config)

    app = FastAPI(title="learn-english", version="0.1.0")

    # 允许本地 Vite 开发服务器（5173）与 WebView2 跨域访问本地后端接口
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Speech-Engine", "X-Cache-Hit", "X-Trace-Id"],
    )

    @app.get("/api/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        """返回后端运行状态与当前模型/语音引擎摘要。

        :returns: 健康状态响应对象。
        """
        return HealthResponse(
            status="ok",
            model=config.llm.model,
            speech_engine=config.speech.engine,
            fallback_engine=config.speech.fallback_engine,
            api_key_configured=bool(config.llm_api_key),
        )

    @app.get("/api/config", response_model=FrontendConfigResponse)
    async def frontend_config() -> FrontendConfigResponse:
        """返回前端卡片初始化所需的非敏感偏好配置。

        :returns: 前端配置响应对象。
        """
        return FrontendConfigResponse(
            font_size=config.desktop.font_size,
            window_width=config.desktop.window_width,
            window_height=config.desktop.window_height,
            default_accent=config.speech.default_accent,
            hotkey=config.desktop.hotkey,
            api_key_configured=bool(config.llm_api_key),
        )

    @app.post("/api/lookup/stream")
    async def lookup_stream(request: LookupRequest) -> StreamingResponse:
        """以 SSE 流式推送「Markdown + ``<speak>``」划词学习卡片。

        :param request: 划词解析 HTTP 请求体。
        :returns: ``text/event-stream`` 流式响应。
        """
        trace_id = new_trace_id()
        param = LookupParam(
            text=request.text,
            context_sentence=request.context_sentence,
            source_hint=request.source_hint,
            accent=request.accent,
        )

        async def event_generator() -> AsyncIterator[str]:
            """将服务层流式分片转换为 SSE 事件序列并捕获领域异常。"""
            try:
                async for chunk in resolved_lookup.stream_lookup(param, trace_id=trace_id):
                    if chunk.done:
                        yield _format_sse_event("done", {"trace_id": trace_id})
                    elif chunk.delta:
                        yield _format_sse_event(
                            "chunk",
                            {"delta": chunk.delta, "trace_id": trace_id},
                        )
            except (ValidationError, ConfigError, ExternalServiceError) as exc:
                _LOGGER.warning("流式查词业务失败: trace=%s, err=%s", trace_id, exc)
                yield _format_sse_event(
                    "error",
                    {"message": str(exc), "trace_id": trace_id},
                )
            except Exception as exc:
                _LOGGER.exception("流式查词发生未预期异常: trace=%s", trace_id)
                yield _format_sse_event(
                    "error",
                    {"message": f"服务内部异常: {exc}", "trace_id": trace_id},
                )

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Trace-Id": trace_id,
            },
        )

    @app.post("/api/speech")
    async def speech(request: SpeakRequest) -> Response:
        """合成指定英文词句的语音并返回音频字节流。

        :param request: 语音合成 HTTP 请求体。
        :returns: 音频二进制响应，附带引擎与缓存命中响应头。
        :raises HTTPException: 参数错误返回 400，语音引擎不可用返回 502。
        """
        trace_id = new_trace_id()
        param = SpeakParam(
            text=request.text,
            accent=request.accent,
            speed=request.speed,
        )

        try:
            result = await asyncio.to_thread(
                resolved_speech.synthesize,
                param,
                trace_id=trace_id,
            )
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ExternalServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        return Response(
            content=result.audio_bytes,
            media_type=result.media_type,
            headers={
                "X-Speech-Engine": result.engine,
                "X-Cache-Hit": "true" if result.cache_hit else "false",
                "X-Trace-Id": result.trace_id or trace_id,
            },
        )

    # 必须在所有 /api/* 路由注册之后挂载静态产物，避免通配路由拦截接口请求
    dist_dir = config.project_root / "frontend" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app
