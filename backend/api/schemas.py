"""FastAPI 接入层请求与响应模型定义。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class LookupRequest(BaseModel):
    """流式划词解析接口请求体。"""

    #: 用户选中的英文单词、短语或完整句子
    text: str = Field(..., min_length=1)
    #: 选中文本所在的上下文原句（可选）
    context_sentence: str | None = None
    #: 阅读来源提示，例如书名或网页标题（可选）
    source_hint: str | None = None
    #: 期望默认朗读口音（``us`` 或 ``uk``）
    accent: str = "us"


class SpeakRequest(BaseModel):
    """语音合成接口请求体。"""

    #: 待朗读的标准英文单词或完整句子
    text: str = Field(..., min_length=1)
    #: 朗读口音（``us`` 或 ``uk``）
    accent: str = "us"
    #: 朗读语速倍率（范围 ``0.5`` ~ ``2.0``）
    speed: float = 1.0


class HealthResponse(BaseModel):
    """服务健康检查响应体。"""

    #: 服务运行状态标识
    status: str
    #: 当前配置的推理模型名称
    model: str
    #: 当前配置的主力语音引擎名称
    speech_engine: str
    #: 当前配置的兜底语音引擎名称
    fallback_engine: str
    #: 是否已配置有效的 DeepSeek API 密钥
    api_key_configured: bool


class FrontendConfigResponse(BaseModel):
    """提供给前端界面初始化的非敏感配置响应体。"""

    #: 卡片正文默认字号（单位：像素）
    font_size: int
    #: 悬浮窗默认宽度（单位：像素）
    window_width: int
    #: 悬浮窗默认高度（单位：像素）
    window_height: int
    #: 默认朗读口音（``us`` 或 ``uk``）
    default_accent: str
    #: 当前配置的全局划词热键
    hotkey: str
    #: 是否已配置有效的 DeepSeek API 密钥
    api_key_configured: bool
