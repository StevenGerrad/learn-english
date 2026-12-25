"""FastAPI 接入层应用工厂：提供 SSE 流式查词、并发音频预热、TTS 音频流与静态前端托管。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
import json

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.api.schemas import (
    FrontendConfigResponse,
    HealthResponse,
    LookupAuditRequest,
    LookupRequest,
    SpeakRequest,
)
from backend.audit.audit_service import CardAuditService
from backend.audit.deepseek_audit_service import OpenAICompatCardAuditService
from backend.audit.dto.audit_service_dto import CardAuditParam
from backend.common.config import AppConfig, normalize_platform_name
from backend.common.errors import (
    ConfigError,
    ExternalServiceError,
    SpeechTimeoutError,
    ValidationError,
)
from backend.common.logging import get_logger, new_trace_id
from backend.common.tag_protocol import get_supported_tag_names
from backend.grounding.composite_grounding_service import CompositeGroundingService
from backend.grounding.dto.grounding_service_dto import GroundingQuery
from backend.grounding.grounding_service import GroundingService
from backend.grounding.providers import build_grounding_channels
from backend.lookup.deepseek_lookup_service import OpenAICompatLookupService
from backend.lookup.dto.lookup_service_dto import LookupParam
from backend.lookup.lookup_service import LookupService
from backend.lookup.speak_tag_extractor import SpeakTagExtractor
from backend.speech.default_speech_service import DefaultSpeechService
from backend.speech.dto.speech_service_dto import SpeakParam
from backend.speech.edge_engine import EdgeSpeechEngine
from backend.speech.kokoro_engine import KokoroSpeechEngine
from backend.speech.speech_service import SpeechEngine, SpeechService
from backend.storage.word_audio_repository import FileWordAudioRepository

_LOGGER = get_logger(__name__)


@dataclass
class RuntimeStatus:
    """桌面端与服务共享的运行期状态快照。"""

    #: 全局热键是否已成功注册并处于监听状态
    hotkey_active: bool = True
    #: 全局热键注册失败时的错误信息
    hotkey_error: str | None = None
    #: 实时查询跨应用划词权限是否就绪的钩子（Windows 默认恒返回 ``True``，macOS 查询 ``AXIsProcessTrusted``）
    check_accessibility: Callable[[], bool] = field(default=lambda: True)


def _create_engine_by_name(name: str, config: AppConfig) -> SpeechEngine:
    """根据配置中的引擎名称构建对应的语音引擎实例。

    :param name: 引擎标识（``kokoro`` 或 ``edge``）。
    :param config: 应用全局配置对象。
    :returns: 实现 :class:`SpeechEngine` 协议的引擎实例。
    """
    normalized = name.strip().lower()
    if normalized == "kokoro":
        model_dir = config.project_root / config.speech.model_dir
        return KokoroSpeechEngine(
            model_dir=model_dir,
            intra_op_threads=config.speech.intra_op_threads,
        )
    return EdgeSpeechEngine()


def build_default_speech_service(config: AppConfig) -> SpeechService:
    """按配置组装带有内存 LRU 缓存、单词持久化、优先级并发与超时控制的语音合成服务。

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
    word_repository = FileWordAudioRepository(config.project_root / "audio_cache")
    return DefaultSpeechService(
        primary_engine=primary,
        fallback_engine=fallback,
        lru_cache_size=config.speech.lru_cache_size,
        word_repository=word_repository,
        max_concurrency=config.speech.max_concurrency,
        request_timeout_seconds=config.speech.request_timeout_seconds,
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
    grounding_service: GroundingService | None = None,
    audit_service: CardAuditService | None = None,
    runtime_status: RuntimeStatus | None = None,
) -> FastAPI:
    """构建并配置 FastAPI 应用实例。

    支持通过参数注入 Mock 服务实例以方便集成测试；未传入时自动装配默认实现。

    :param config: 应用全局配置对象。
    :param lookup_service: 可选自定义划词解析服务实现。
    :param speech_service: 可选自定义语音合成服务实现。
    :param grounding_service: 可选自定义外部权威词典检索服务实现。
    :param audit_service: 可选自定义卡片防幻觉核验服务实现。
    :param runtime_status: 可选桌面运行期状态对象（用于透出全局热键注册结果）。
    :returns: 完成路由注册与静态资源挂载的 :class:`FastAPI` 实例。
    """
    resolved_lookup: LookupService = lookup_service or OpenAICompatLookupService(config)
    resolved_speech: SpeechService = speech_service or build_default_speech_service(config)
    resolved_grounding: GroundingService = grounding_service or CompositeGroundingService(
        build_grounding_channels(config)
    )
    resolved_audit: CardAuditService = audit_service or OpenAICompatCardAuditService(config)
    resolved_status = runtime_status or RuntimeStatus()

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
            provider=config.llm.provider,
            model=config.llm.model,
            speech_engine=config.speech.engine,
            fallback_engine=config.speech.fallback_engine,
            api_key_configured=bool(config.llm_api_key),
        )

    @app.get("/api/config", response_model=FrontendConfigResponse)
    async def frontend_config() -> FrontendConfigResponse:
        """返回前端卡片初始化所需的非敏感偏好配置及热键状态。

        :returns: 前端配置响应对象。
        """
        return FrontendConfigResponse(
            font_size=config.desktop.font_size,
            window_width=config.desktop.window_width,
            window_height=config.desktop.window_height,
            default_accent=config.speech.default_accent,
            hotkey=config.desktop.hotkey,
            hotkey_label=config.desktop.formatted_hotkey(),
            platform=normalize_platform_name(),
            accessibility_trusted=bool(resolved_status.check_accessibility()),
            hotkey_active=resolved_status.hotkey_active,
            hotkey_error=resolved_status.hotkey_error,
            supported_tags=list(get_supported_tag_names()),
            api_key_configured=bool(config.llm_api_key),
            grounding_enabled=config.grounding.enabled,
            hallucination_countdown_seconds=config.grounding.hallucination_countdown_seconds,
        )

    @app.post("/api/lookup/stream")
    async def lookup_stream(request: LookupRequest) -> StreamingResponse:
        """以 SSE 流式推送「Markdown + ``<speak>``」划词学习卡片，并实时并发预热音频。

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
        extractor = SpeakTagExtractor()
        card_generation = resolved_speech.begin_card_generation()
        speak_order = 0

        async def event_generator() -> AsyncIterator[str]:
            """将服务层流式分片转换为 SSE 事件序列，并按出现顺序投入优先级并发预热。"""
            nonlocal speak_order
            try:
                async for chunk in resolved_lookup.stream_lookup(param, trace_id=trace_id):
                    if chunk.done:
                        yield _format_sse_event("done", {"trace_id": trace_id})
                    elif chunk.delta:
                        # 按卡片中 <speak> 出现的先后顺序投递预热任务，保证首个单词最先就绪
                        for speak_text, speak_accent in extractor.feed(
                            chunk.delta,
                            default_accent=request.accent,
                        ):
                            resolved_speech.prefetch_async(
                                SpeakParam(
                                    text=speak_text,
                                    accent=speak_accent,
                                    speed=config.speech.default_speed,
                                ),
                                trace_id=trace_id,
                                order=speak_order,
                                generation=card_generation,
                            )
                            speak_order += 1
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

    @app.post("/api/lookup/audit")
    async def lookup_audit(request: LookupAuditRequest) -> StreamingResponse:
        """在首轮流式卡片生成后，隐式检索权威词典并执行幻觉核验与内容补充分析（SSE 进度推送）。

        :param request: 后台核验 HTTP 请求体。
        :returns: 依次推送 ``progress`` / ``warning`` / ``result`` 或 ``error`` 的 SSE 流响应。
        """
        trace_id = new_trace_id()

        async def audit_event_generator() -> AsyncIterator[str]:
            """分阶段推送后台检索与防幻觉审校进度，并在生成修订稿时提前预热新音频。"""
            if not config.grounding.enabled:
                yield _format_sse_event(
                    "result",
                    {
                        "verdict": "skipped",
                        "summary": "后台防幻觉核验已关闭",
                        "issues": [],
                        "enrichments": [],
                        "revised_markdown": "",
                        "sources_used": [],
                        "trace_id": trace_id,
                    },
                )
                return

            try:
                yield _format_sse_event(
                    "progress",
                    {
                        "stage": "fetching_sources",
                        "percent": 25,
                        "label": "正在检索离线/在线权威词典...",
                        "trace_id": trace_id,
                    },
                )
                grounding_result = await resolved_grounding.gather(
                    GroundingQuery(
                        text=request.text,
                        context_sentence=request.context_sentence,
                    ),
                    trace_id=trace_id,
                )

                # 任何单源离线损坏或在线超时都立即推送 warning 供前端短时报错飘条提醒
                for failure in grounding_result.failures:
                    yield _format_sse_event(
                        "warning",
                        {
                            "source_id": failure.source_id,
                            "source_name": failure.source_name,
                            "transport": failure.transport,
                            "message": failure.message,
                            "trace_id": trace_id,
                        },
                    )

                if grounding_result.scope == "sentence":
                    yield _format_sse_event(
                        "progress",
                        {
                            "stage": "done",
                            "percent": 100,
                            "label": "整句模式 · 已跳过词典核验",
                            "trace_id": trace_id,
                        },
                    )
                    yield _format_sse_event(
                        "result",
                        {
                            "verdict": "skipped",
                            "summary": grounding_result.skip_reason or "整句模式，已跳过词典词条核验",
                            "issues": [],
                            "enrichments": [],
                            "revised_markdown": "",
                            "sources_used": [],
                            "trace_id": trace_id,
                        },
                    )
                    return

                if not grounding_result.evidences:
                    # 全部渠道报错导致零证据时，按错误态通知前端弹窗
                    if grounding_result.failures:
                        yield _format_sse_event(
                            "error",
                            {
                                "message": "外部权威词典均不可用，本次无法完成幻觉核验",
                                "trace_id": trace_id,
                            },
                        )
                        return

                    yield _format_sse_event(
                        "progress",
                        {
                            "stage": "done",
                            "percent": 100,
                            "label": "词典未收录该短语 · 已跳过",
                            "trace_id": trace_id,
                        },
                    )
                    yield _format_sse_event(
                        "result",
                        {
                            "verdict": "skipped",
                            "summary": grounding_result.skip_reason
                            or "权威词典未收录该复合短语，已跳过核验",
                            "issues": [],
                            "enrichments": [],
                            "revised_markdown": "",
                            "sources_used": [],
                            "trace_id": trace_id,
                        },
                    )
                    return

                # 按出现顺序去重来源名称，避免词组分词检索出多个实词时重复展示同一词典名
                sources_used = list(dict.fromkeys(ev.source_name for ev in grounding_result.evidences))
                yield _format_sse_event(
                    "progress",
                    {
                        "stage": "auditing",
                        "percent": 65,
                        "label": f"正在对照 {' / '.join(sources_used)} 核验幻觉与补充内容...",
                        "sources_used": sources_used,
                        "trace_id": trace_id,
                    },
                )

                audit_result = await resolved_audit.audit(
                    CardAuditParam(
                        text=request.text,
                        draft_markdown=request.draft_markdown,
                        evidences=grounding_result.evidences,
                        context_sentence=request.context_sentence,
                        accent=request.accent,
                    ),
                    trace_id=trace_id,
                )

                # 若产出了修订版卡片，提前把新增 <speak> 标签投入后台预热，替换后首点即播
                if audit_result.revised_markdown:
                    rev_extractor = SpeakTagExtractor()
                    for idx, (speak_text, speak_accent) in enumerate(
                        rev_extractor.feed(
                            audit_result.revised_markdown,
                            default_accent=request.accent,
                        )
                    ):
                        resolved_speech.prefetch_async(
                            SpeakParam(
                                text=speak_text,
                                accent=speak_accent,
                                speed=config.speech.default_speed,
                            ),
                            trace_id=trace_id,
                            order=100 + idx,
                        )

                yield _format_sse_event(
                    "progress",
                    {
                        "stage": "done",
                        "percent": 100,
                        "label": "权威词典核验完成",
                        "sources_used": list(audit_result.sources_used),
                        "trace_id": trace_id,
                    },
                )
                yield _format_sse_event(
                    "result",
                    {
                        "verdict": audit_result.verdict,
                        "summary": audit_result.summary,
                        "issues": list(audit_result.issues),
                        "enrichments": list(audit_result.enrichments),
                        "revised_markdown": audit_result.revised_markdown,
                        "sources_used": list(audit_result.sources_used),
                        "trace_id": audit_result.trace_id,
                    },
                )
            except (ValidationError, ConfigError, ExternalServiceError) as exc:
                _LOGGER.warning("后台防幻觉核验失败: trace=%s, err=%s", trace_id, exc)
                yield _format_sse_event(
                    "error",
                    {"message": str(exc), "trace_id": trace_id},
                )
            except Exception as exc:
                _LOGGER.exception("后台防幻觉核验发生未预期异常: trace=%s", trace_id)
                yield _format_sse_event(
                    "error",
                    {"message": f"后台核验内部异常: {exc}", "trace_id": trace_id},
                )

        return StreamingResponse(
            audit_event_generator(),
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
                timeout_seconds=config.speech.request_timeout_seconds,
            )
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except SpeechTimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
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
