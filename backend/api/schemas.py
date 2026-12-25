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


class LookupAuditRequest(BaseModel):
    """首轮生成完成后的后台防幻觉核验与内容补充请求体。"""

    #: 用户选中的原始英文单词或词组
    text: str = Field(..., min_length=1)
    #: 首轮流式生成的完整 Markdown 学习卡片正文
    draft_markdown: str = Field(..., min_length=1)
    #: 选中文本所在的上下文原句（可选）
    context_sentence: str | None = None
    #: 默认朗读口音（``us`` 或 ``uk``）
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
    #: 当前激活的大模型提供方标识
    provider: str = ""
    #: 当前配置的推理模型名称
    model: str
    #: 当前配置的主力语音引擎名称
    speech_engine: str
    #: 当前配置的兜底语音引擎名称
    fallback_engine: str
    #: 是否已配置有效的当前大模型提供方 API 密钥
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
    #: 当前配置的全局划词热键原始值（如 ``option+q`` 或 ``alt+q``）
    hotkey: str
    #: 面向界面直接展示的人性化热键标签（如 ``Option + Q`` 或 ``Alt + Q``）
    hotkey_label: str = ""
    #: 当前运行操作系统归一化标识（``macos`` 或 ``windows``）
    platform: str = ""
    #: 当前进程是否已获得跨应用划词所需的系统辅助功能权限（Windows 恒为 ``True``）
    accessibility_trusted: bool = True
    #: 全局热键是否已成功注册并处于监听状态
    hotkey_active: bool = True
    #: 全局热键注册失败时的具体原因说明
    hotkey_error: str | None = None
    #: 后端统一注册的自定义 Markdown 扩展标签列表
    supported_tags: list[str] = Field(default_factory=lambda: ["speak", "tier"])
    #: 是否已配置有效的当前大模型提供方 API 密钥
    api_key_configured: bool
    #: 是否开启后台防幻觉核验与权威内容补充
    grounding_enabled: bool = True
    #: 检测到幻觉后的自动替换倒计时秒数
    hallucination_countdown_seconds: int = 5
