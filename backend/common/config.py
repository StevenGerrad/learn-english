"""项目工程配置、双平台桌面键位隔离、公开提示词绑定与多密钥 ``.env`` 加载模块。

四层配置与资产彻底解耦：
1. 本机私有环境变量（``.env`` / 系统环境变量，兼容 ``vocab_key``）：敏感 API Key 与本机离线词典具体文件路径；
2. 工程运行参数（``config.toml`` / ``config.example.toml``）：超时、温度、并发、端口及 ``[desktop.windows]`` / ``[desktop.macos]`` 桌面参数；
3. 公开词典业务渠道（``grounding_sources.toml``）：外部权威词典接口模板与变量引用声明；
4. 公开跨平台提示词资产（``prompts/*.md``）：各场景系统提示词模板，统一注入自定义标签协议。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import tomllib
from typing import Any

from backend.common.errors import ConfigError
from backend.common.prompt_loader import (
    DEFAULT_AUDIT_PROMPT_REL_PATH,
    DEFAULT_LOOKUP_PROMPT_REL_PATH,
    load_default_audit_prompt,
    load_default_lookup_prompt,
    load_prompt_file,
    render_prompt_template,
)
from backend.common.tag_protocol import VALID_ACCENTS

#: 默认首轮系统提示词（从仓库 ``prompts/lookup_card.md`` 加载并注入标签规则）
DEFAULT_SYSTEM_PROMPT: str = load_default_lookup_prompt()

#: 默认后台防幻觉审校系统提示词（从仓库 ``prompts/card_audit.md`` 加载并注入标签规则）
DEFAULT_AUDIT_SYSTEM_PROMPT: str = load_default_audit_prompt()

#: 支持的口音标识集合
_VALID_ACCENTS = set(VALID_ACCENTS)

#: 支持的划词取词策略集合（兼容 Windows uia 与 macOS ax 命名）
_VALID_SELECTION_MODES = {"hybrid", "uia", "ax", "clipboard"}


def normalize_platform_name(platform_key: str | None = None) -> str:
    """将 ``sys.platform`` 标识归一化为清晰的平台配置节名称。

    :param platform_key: 可选显式平台标识（如 ``"darwin"``、``"win32"``、``"macos"``、``"windows"``）。
    :returns: ``"macos"``、``"windows"`` 或小写原始平台名。
    """
    raw = (platform_key or sys.platform).strip().lower()
    if raw in {"darwin", "macos", "mac"}:
        return "macos"
    if raw.startswith("win"):
        return "windows"
    return raw


def default_hotkey_for_platform(platform_key: str | None = None) -> str:
    """返回指定操作系统最符合日常键位习惯的默认双键划词热键。

    :param platform_key: 可选显式平台标识；默认读取当前运行系统。
    :returns: macOS 返回 ``"option+q"``，Windows 及其他平台返回 ``"alt+q"``。
    """
    if normalize_platform_name(platform_key) == "macos":
        return "option+q"
    return "alt+q"


def format_hotkey_label(hotkey: str, *, platform_key: str | None = None) -> str:
    """将热键配置字符串格式化为符合当前操作系统键位命名的人性化展示标签。

    示例：
    - macOS: ``"option+q"`` -> ``"Option + Q"``，``"cmd+shift+e"`` -> ``"Command + Shift + E"``
    - Windows: ``"alt+q"`` -> ``"Alt + Q"``，``"ctrl+shift+f2"`` -> ``"Ctrl + Shift + F2"``

    :param hotkey: 原始热键配置字符串。
    :param platform_key: 可选目标平台标识；默认取当前运行系统。
    :returns: 适合直接用于启动通知、菜单栏与卡片界面展示的热键文案。
    """
    platform_name = normalize_platform_name(platform_key)
    parts = [part.strip().lower() for part in hotkey.split("+") if part.strip()]
    if not parts:
        return hotkey.strip()

    if platform_name == "macos":
        mod_display = {
            "alt": "Option",
            "option": "Option",
            "opt": "Option",
            "cmd": "Command",
            "command": "Command",
            "win": "Command",
            "super": "Command",
            "ctrl": "Control",
            "control": "Control",
            "shift": "Shift",
        }
    else:
        mod_display = {
            "alt": "Alt",
            "option": "Alt",
            "opt": "Alt",
            "ctrl": "Ctrl",
            "control": "Ctrl",
            "shift": "Shift",
            "win": "Win",
            "super": "Win",
            "cmd": "Win",
            "command": "Win",
        }

    special_key_display = {
        "space": "Space",
        "enter": "Enter",
        "return": "Return",
        "tab": "Tab",
        "esc": "Esc",
        "escape": "Esc",
    }

    formatted: list[str] = []
    for idx, part in enumerate(parts):
        is_last = idx == len(parts) - 1
        if not is_last and part in mod_display:
            formatted.append(mod_display[part])
        elif part in special_key_display:
            formatted.append(special_key_display[part])
        elif part.startswith("f") and part[1:].isdigit():
            formatted.append(part.upper())
        elif len(part) == 1:
            formatted.append(part.upper())
        else:
            formatted.append(mod_display.get(part, part.capitalize()))
    return " + ".join(formatted)


def resolve_chat_completions_url(base_url: str) -> str:
    """将供应商的 ``base_url`` 归一化为 OpenAI 兼容的 ``/chat/completions`` 端点。

    支持传入不带版本路径的根地址（如 ``https://api.deepseek.com``）、
    已包含 ``/v1`` 的地址（如 ``https://tokenhub.tencentmaas.com/v1``），
    或完整端点地址（以 ``/chat/completions`` 结尾）。

    :param base_url: 供应商基础接口地址。
    :returns: 归一化后的完整 ``chat/completions`` 请求地址。
    :raises ConfigError: 当 ``base_url`` 为空时抛出。
    """
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        raise ConfigError("llm.base_url 不能为空。")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


@dataclass(frozen=True)
class LlmProviderConfig:
    """单个 OpenAI 兼容大模型供应商档案配置（来自 ``[llm.providers.<name>]``）。"""

    #: 供应商标识（如 ``deepseek``、``tokenhub``）
    name: str
    #: OpenAI 兼容接口基础地址
    base_url: str
    #: 该供应商下使用的模型标识
    model: str
    #: 可选自定义密钥环境变量名（留空时按 ``<NAME>_API_KEY`` 推导）
    api_key_env: str = ""
    #: 透传给 Chat Completions 请求体的供应商扩展参数
    extra_body: dict[str, Any] = field(default_factory=dict)
    #: 后台审校是否支持 ``response_format={"type": "json_object"}``
    supports_json_mode: bool = True


@dataclass(frozen=True)
class LlmConfig:
    """大模型推理相关配置。"""

    #: 当前激活的模型提供方标识（用于匹配 ``[llm.providers.<name>]`` 及推导密钥名）
    provider: str = "deepseek"
    #: OpenAI 兼容接口基础地址
    base_url: str = "https://api.deepseek.com"
    #: 推理模型名称
    model: str = "deepseek-chat"
    #: 单次请求超时时间（单位：秒，必须大于 0）
    timeout_seconds: float = 30.0
    #: 采样温度（范围 ``0.0`` ~ ``2.0``）
    temperature: float = 0.3
    #: 单次回复最大输出 Token 数（必须大于 0）
    max_tokens: int = 1024
    #: 首轮学习卡片提示词文件路径（相对项目根目录，默认 ``prompts/lookup_card.md``）
    prompt_file: str = DEFAULT_LOOKUP_PROMPT_REL_PATH
    #: 渲染完毕的首轮学习卡片系统提示词文本
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    #: 可选自定义密钥环境变量名（留空时按 ``<PROVIDER>_API_KEY`` 推导）
    api_key_env: str = ""
    #: 透传给 Chat Completions 请求体的供应商扩展参数
    extra_body: dict[str, Any] = field(default_factory=dict)
    #: 后台审校是否支持 ``response_format={"type": "json_object"}``
    supports_json_mode: bool = True
    #: 已登记的多供应商档案映射（键为小写供应商名）
    providers: dict[str, LlmProviderConfig] = field(default_factory=dict)


@dataclass(frozen=True)
class SpeechConfig:
    """语音合成与内存缓存配置。"""

    #: 主力语音引擎名称（默认开箱即用的在线 ``edge``，可按需切换为纯本地离线 ``kokoro``）
    engine: str = "edge"
    #: 兜底引擎名称（默认留空关闭在线兜底，保持纯本地低延迟体验）
    fallback_engine: str = ""
    #: 默认朗读口音（``us`` 表示美音，``uk`` 表示英音）
    default_accent: str = "us"
    #: 默认朗读语速倍率（范围 ``0.5`` ~ ``2.0``）
    default_speed: float = 1.0
    #: 进程内存 LRU 音频缓存最大条数（0 表示不缓存）
    lru_cache_size: int = 64
    #: 本地 Kokoro ONNX 模型文件目录（相对项目根目录）
    model_dir: str = "models/kokoro"
    #: 语音合成最大并发数（适配 6 核 CPU：默认 3 并发 × 每任务 2 核）
    max_concurrency: int = 3
    #: 单次 ONNX 推理使用的 CPU 线程数上限
    intra_op_threads: int = 2
    #: 用户主动点击朗读的最长等待超时时间（单位：秒）
    request_timeout_seconds: float = 3.0


@dataclass(frozen=True)
class DesktopConfig:
    """桌面悬浮窗与按操作系统隔离的热键交互配置。"""

    #: 当前生效的全局划词唤起热键组合（macOS 默认 ``option+q``，Windows 默认 ``alt+q``）
    hotkey: str = field(default_factory=default_hotkey_for_platform)
    #: 悬浮窗默认宽度（单位：像素，最小 300）
    window_width: int = 600
    #: 悬浮窗默认高度（单位：像素，最小 300）
    window_height: int = 620
    #: 卡片正文默认字号（单位：像素，范围 10 ~ 36）
    font_size: int = 13
    #: 是否默认保持窗口置顶
    always_on_top: bool = True
    #: 划词取词策略（``hybrid`` | ``uia`` | ``ax`` | ``clipboard``）
    selection_mode: str = "hybrid"

    def formatted_hotkey(self, *, platform_key: str | None = None) -> str:
        """返回当前热键在目标平台下的人性化展示文案（如 ``Option + Q`` 或 ``Alt + Q``）。

        :param platform_key: 可选显式平台标识。
        :returns: 格式化后的热键标签字符串。
        """
        return format_hotkey_label(self.hotkey, platform_key=platform_key)


@dataclass(frozen=True)
class ServerConfig:
    """本地 HTTP/SSE 服务监听配置。"""

    #: 本地服务绑定主机地址
    host: str = "127.0.0.1"
    #: 本地服务监听端口（范围 1 ~ 65535）
    port: int = 18765


@dataclass(frozen=True)
class GroundingConfig:
    """后台防幻觉核验与内容补充的工程运行配置。"""

    #: 是否启用首轮生成后的后台权威核验
    enabled: bool = True
    #: 外部词典业务渠道配置文件名（相对项目根目录）
    sources_file: str = "grounding_sources.toml"
    #: 后台审校系统提示词文件路径（相对项目根目录，默认 ``prompts/card_audit.md``）
    audit_prompt_file: str = DEFAULT_AUDIT_PROMPT_REL_PATH
    #: 渲染完毕的后台防幻觉审校系统提示词文本
    audit_system_prompt: str = DEFAULT_AUDIT_SYSTEM_PROMPT
    #: 单个在线词典接口超时时间（单位：秒，必须大于 0）
    timeout_seconds: float = 6.0
    #: 检测到幻觉后自动替换的倒计时秒数（必须大于等于 1）
    hallucination_countdown_seconds: int = 5
    #: 后台审校调用的大模型采样温度（范围 ``0.0`` ~ ``2.0``）
    audit_temperature: float = 0.1
    #: 后台审校回复的最大 Token 数（必须大于 0）
    audit_max_tokens: int = 1400


@dataclass(frozen=True)
class GroundingSourceConfig:
    """单个外部权威词典渠道的公开业务配置（来自 ``grounding_sources.toml``）。"""

    #: 渠道唯一标识（例如 ``wiktionary``、``merriam_webster``）
    id: str
    #: 面向日志与前端展示的词典名称
    name: str
    #: 适配器实现类型（``wiktionary`` | ``merriam_webster`` | ``freedictionaryapi``）
    provider: str
    #: 是否启用该词典渠道
    enabled: bool = True
    #: 引用 ``.env`` 中的本机离线词典具体文件路径变量名（留空表示纯在线渠道）
    offline_path_env: str = ""
    #: 该词典对应的公开在线接口地址模板（留空表示纯离线渠道）
    online_url: str = ""
    #: 该渠道所需的敏感密钥环境变量名（引用 ``.env`` 中的键名，留空表示免密钥）
    api_key_name: str = ""


@dataclass(frozen=True)
class AppConfig:
    """应用运行期聚合配置对象。"""

    #: 项目根目录绝对路径
    project_root: Path
    #: 大模型配置节
    llm: LlmConfig
    #: 语音合成配置节
    speech: SpeechConfig
    #: 桌面交互配置节
    desktop: DesktopConfig
    #: 本地服务配置节
    server: ServerConfig
    #: 后台防幻觉核验工程配置节
    grounding: GroundingConfig = field(default_factory=GroundingConfig)
    #: 外部权威词典业务渠道配置列表
    grounding_sources: tuple[GroundingSourceConfig, ...] = ()
    #: 从项目根目录 ``.env``（及可选 ``vocab_key``）加载的全部私有密钥映射
    secrets: dict[str, str] = field(default_factory=dict)

    def get_secret(self, key_name: str) -> str:
        """按标准优先级解析指定名称的访问密钥。

        非空系统环境变量优先于项目根目录 ``.env`` 中的配置。

        :param key_name: 密钥环境变量名，例如 ``DEEPSEEK_API_KEY``。
        :returns: 去除首尾空白后的密钥字符串；未配置时返回空字符串。
        """
        env_val = os.environ.get(key_name, "").strip()
        if env_val:
            return env_val
        return self.secrets.get(key_name, "").strip()

    @property
    def llm_api_key_name(self) -> str:
        """返回当前 ``llm`` 配置对应的标准密钥环境变量名。

        优先使用当前供应商档案显式声明的 ``api_key_env``，否则按 ``<PROVIDER>_API_KEY`` 推导。

        :returns: 形如 ``"DEEPSEEK_API_KEY"`` 或 ``"TOKENHUB_API_KEY"`` 的大写密钥名。
        """
        explicit = self.llm.api_key_env.strip()
        if explicit:
            return explicit
        return f"{self.llm.provider.strip().upper()}_API_KEY"

    @property
    def llm_api_key(self) -> str:
        """返回当前活跃大模型提供方对应的访问密钥。

        :returns: 解析后的 API Key 字符串；未配置时返回空字符串。
        """
        return self.get_secret(self.llm_api_key_name)


def load_env_file(env_file: Path) -> dict[str, str]:
    """解析 ``.env`` 键值对文件（兼容 UTF-8 BOM）。

    使用标准库直接解析，无需额外第三方依赖：
    - 忽略空行与 ``#`` 开头的注释行；
    - 仅按第一个 ``=`` 拆分，保留密钥值中可能含有的 ``=``；
    - 自动剥离值两侧成对的单引号或双引号。

    :param env_file: 密钥文件路径（如项目根目录 ``.env``）。
    :returns: 由密钥名称到密钥值的映射字典；文件不存在时返回空字典。
    :raises ConfigError: 当存在无法解析的非法行（缺少 ``=`` 或键名为空）或读取失败时抛出。
    """
    if not env_file.exists():
        return {}

    keys: dict[str, str] = {}
    try:
        content = env_file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"读取密钥文件失败: {env_file}") from exc

    for line_no, raw_line in enumerate(content.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigError(f"密钥文件 {env_file.name} 第 {line_no} 行格式无效，缺少 '=' 分隔符。")

        name, value = line.split("=", 1)
        clean_name = name.strip()
        clean_value = value.strip()
        if not clean_name:
            raise ConfigError(f"密钥文件 {env_file.name} 第 {line_no} 行键名为空。")

        # 剥离用户可能习惯性包裹的成对引号
        if len(clean_value) >= 2 and clean_value[0] == clean_value[-1] and clean_value[0] in {'"', "'"}:
            clean_value = clean_value[1:-1]

        keys[clean_name] = clean_value

    return keys


def load_vocab_keys(key_file: Path) -> dict[str, str]:
    """兼容旧版 ``vocab_key`` 命名的密钥解析辅助函数。

    :param key_file: 密钥文件路径。
    :returns: 由密钥名称到密钥值的映射字典。
    :raises ConfigError: 当格式无效或读取失败时抛出。
    """
    return load_env_file(key_file)


def _read_toml_data(project_root: Path) -> dict[str, Any]:
    """按优先级读取 TOML 配置数据。

    优先读取 ``config.toml``；若不存在则回退读取 ``config.example.toml``；
    两者均不存在时返回空字典以启用内置默认配置。

    :param project_root: 项目根目录路径。
    :returns: 解析后的 TOML 字典结构。
    :raises ConfigError: 当 TOML 语法错误或文件读取失败时抛出。
    """
    config_path = project_root / "config.toml"
    example_path = project_root / "config.example.toml"
    target = config_path if config_path.exists() else (example_path if example_path.exists() else None)
    if target is None:
        return {}

    try:
        with target.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"解析配置文件失败: {target}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"配置文件根节点必须为表结构: {target}")
    return data


def _read_grounding_sources(
    project_root: Path,
    sources_file: str,
) -> tuple[GroundingSourceConfig, ...]:
    """加载公开的外部权威词典业务渠道配置文件（默认 ``grounding_sources.toml``）。

    :param project_root: 项目根目录路径。
    :param sources_file: 工程配置中指定的业务数据源配置文件路径。
    :returns: 解析完成的 :class:`GroundingSourceConfig` 不可变元组。
    :raises ConfigError: 当 TOML 语法错误或 ``[[sources]]`` 字段格式非法时抛出。
    """
    target = Path(sources_file)
    if not target.is_absolute():
        target = project_root / target

    if not target.exists():
        return ()

    try:
        with target.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"解析外部词典业务配置文件失败: {target}") from exc

    raw_sources = data.get("sources", [])
    if not isinstance(raw_sources, list):
        raise ConfigError(f"外部词典配置文件中的 sources 必须为数组表: {target}")

    sources: list[GroundingSourceConfig] = []
    for idx, item in enumerate(raw_sources):
        if not isinstance(item, dict):
            raise ConfigError(f"外部词典配置第 {idx + 1} 项必须为表结构: {target}")
        source_id = str(item.get("id", "")).strip()
        provider = str(item.get("provider", "")).strip().lower()
        name = str(item.get("name", source_id)).strip() or source_id
        sources.append(
            GroundingSourceConfig(
                id=source_id,
                name=name,
                provider=provider,
                enabled=bool(item.get("enabled", True)),
                offline_path_env=str(item.get("offline_path_env", "")).strip(),
                online_url=str(item.get("online_url", "")).strip(),
                api_key_name=str(item.get("api_key_name", "")).strip(),
            )
        )
    return tuple(sources)


def _resolve_platform_desktop_config(
    desktop_raw: dict[str, Any],
    *,
    platform_key: str | None = None,
) -> DesktopConfig:
    """按当前操作系统合并通用 ``[desktop]`` 与平台专属 ``[desktop.windows]`` / ``[desktop.macos]`` 配置。

    热键解析优先级：
    1. ``[desktop.<platform>].hotkey``（按平台彻底隔离 Windows ``alt+q`` 与 macOS ``option+q``）；
    2. ``[desktop].hotkey``（向后兼容旧版顶层单字段写法）；
    3. 平台内置默认值（macOS 为 ``option+q``，Windows 为 ``alt+q``）。

    :param desktop_raw: TOML 中的 ``[desktop]`` 字典。
    :param platform_key: 可选显式平台标识（便于跨平台单元测试）。
    :returns: 解析后的 :class:`DesktopConfig` 实例。
    """
    platform_name = normalize_platform_name(platform_key)
    sub_raw = desktop_raw.get(platform_name, {})
    if not isinstance(sub_raw, dict):
        raise ConfigError(f"配置文件 [desktop.{platform_name}] 必须为表结构。")

    def _pick(field_name: str, default_val: Any) -> Any:
        if field_name in sub_raw and sub_raw[field_name] is not None:
            return sub_raw[field_name]
        if field_name in desktop_raw and desktop_raw[field_name] is not None:
            return desktop_raw[field_name]
        return default_val

    raw_hotkey = str(_pick("hotkey", default_hotkey_for_platform(platform_key))).strip()
    if not raw_hotkey:
        raw_hotkey = default_hotkey_for_platform(platform_key)

    return DesktopConfig(
        hotkey=raw_hotkey,
        window_width=int(_pick("window_width", DesktopConfig.window_width)),
        window_height=int(_pick("window_height", DesktopConfig.window_height)),
        font_size=int(_pick("font_size", DesktopConfig.font_size)),
        always_on_top=bool(_pick("always_on_top", DesktopConfig.always_on_top)),
        selection_mode=str(_pick("selection_mode", DesktopConfig.selection_mode)).strip().lower(),
    )


def _validate_config(
    app_config: AppConfig,
    *,
    require_api_key: bool,
) -> None:
    """校验聚合配置的数值范围与必填密钥。

    :param app_config: 已组装完成的聚合配置对象。
    :param require_api_key: 是否强制要求当前活跃提供方的 API Key 非空。
    :raises ConfigError: 当任一字段越界或必填密钥缺失时抛出。
    """
    llm = app_config.llm
    speech = app_config.speech
    desktop = app_config.desktop
    server = app_config.server

    if not llm.provider.strip():
        raise ConfigError("llm.provider 不能为空。")
    if not llm.base_url.strip():
        raise ConfigError("llm.base_url 不能为空。")
    if not llm.model.strip():
        raise ConfigError("llm.model 不能为空。")
    if llm.timeout_seconds <= 0:
        raise ConfigError("llm.timeout_seconds 必须大于 0。")
    if not (0.0 <= llm.temperature <= 2.0):
        raise ConfigError("llm.temperature 必须在 0.0 到 2.0 之间。")
    if llm.max_tokens <= 0:
        raise ConfigError("llm.max_tokens 必须大于 0。")
    if not llm.system_prompt.strip():
        raise ConfigError("llm.system_prompt 不能为空。")

    if speech.default_accent not in _VALID_ACCENTS:
        raise ConfigError(f"speech.default_accent 必须为 {_VALID_ACCENTS} 之一。")
    if not (0.5 <= speech.default_speed <= 2.0):
        raise ConfigError("speech.default_speed 必须在 0.5 到 2.0 之间。")
    if speech.lru_cache_size < 0:
        raise ConfigError("speech.lru_cache_size 不能为负数。")
    if speech.max_concurrency < 1:
        raise ConfigError("speech.max_concurrency 必须大于等于 1。")
    if speech.intra_op_threads < 1:
        raise ConfigError("speech.intra_op_threads 必须大于等于 1。")
    if speech.request_timeout_seconds <= 0:
        raise ConfigError("speech.request_timeout_seconds 必须大于 0。")

    if desktop.window_width < 300 or desktop.window_height < 300:
        raise ConfigError("desktop 窗口宽高不能小于 300 像素。")
    if not (10 <= desktop.font_size <= 36):
        raise ConfigError("desktop.font_size 必须在 10 到 36 之间。")
    if desktop.selection_mode not in _VALID_SELECTION_MODES:
        raise ConfigError(f"desktop.selection_mode 必须为 {_VALID_SELECTION_MODES} 之一。")

    if not (1 <= server.port <= 65535):
        raise ConfigError("server.port 必须在 1 到 65535 之间。")

    grounding = app_config.grounding
    if grounding.timeout_seconds <= 0:
        raise ConfigError("grounding.timeout_seconds 必须大于 0。")
    if grounding.hallucination_countdown_seconds < 1:
        raise ConfigError("grounding.hallucination_countdown_seconds 必须大于等于 1。")
    if not (0.0 <= grounding.audit_temperature <= 2.0):
        raise ConfigError("grounding.audit_temperature 必须在 0.0 到 2.0 之间。")
    if grounding.audit_max_tokens <= 0:
        raise ConfigError("grounding.audit_max_tokens 必须大于 0。")
    if not grounding.audit_system_prompt.strip():
        raise ConfigError("grounding.audit_system_prompt 不能为空。")

    seen_source_ids: set[str] = set()
    for src in app_config.grounding_sources:
        if not src.id:
            raise ConfigError("grounding_sources 中存在空的渠道 id。")
        if src.id in seen_source_ids:
            raise ConfigError(f"grounding_sources 中存在重复渠道 id: {src.id}")
        seen_source_ids.add(src.id)
        if not src.provider:
            raise ConfigError(f"grounding_sources 渠道 {src.id} 缺少 provider 字段。")

    if require_api_key and not app_config.llm_api_key:
        key_name = app_config.llm_api_key_name
        raise ConfigError(f"未配置 {key_name}，请在项目根目录 .env 或环境变量中设置。")


def load_app_config(
    project_root: Path,
    *,
    require_api_key: bool = False,
    platform_key: str | None = None,
) -> AppConfig:
    """加载并校验完整的工程配置、公开提示词文件、词典渠道与多密钥 ``.env``。

    配置加载优先级：
    1. 工程配置：``config.toml`` > ``config.example.toml`` > 内置默认值；
    2. 桌面配置：``[desktop.<macos|windows>]`` > ``[desktop]`` > 平台内置默认值；
    3. 提示词资产：内联 ``system_prompt``（兼容旧配置） > ``prompts/*.md`` 提示词文件；
    4. 敏感密钥：非空系统环境变量 > ``.env`` > 兼容旧版 ``vocab_key``。

    :param project_root: 项目根目录路径。
    :param require_api_key: 为 ``True`` 时，若当前提供方对应密钥缺失则立即报错。
    :param platform_key: 可选显式平台标识（默认取当前 ``sys.platform``）。
    :returns: 经过校验的不可变 :class:`AppConfig` 实例。
    :raises ConfigError: 当配置文件格式错误、提示词缺失、字段越界或必填密钥缺失时抛出。
    """
    resolved_root = project_root.resolve()
    raw = _read_toml_data(resolved_root)

    llm_raw = raw.get("llm", {})
    speech_raw = raw.get("speech", {})
    desktop_raw = raw.get("desktop", {})
    server_raw = raw.get("server", {})
    grounding_raw = raw.get("grounding", {})

    # 先加载旧版 vocab_key，再用标准 .env 覆盖，确保 .env 始终拥有更高优先级
    secrets = load_env_file(resolved_root / "vocab_key")
    secrets.update(load_env_file(resolved_root / ".env"))

    prompt_file = (
        str(llm_raw.get("prompt_file", DEFAULT_LOOKUP_PROMPT_REL_PATH)).strip()
        or DEFAULT_LOOKUP_PROMPT_REL_PATH
    )
    inline_prompt = str(llm_raw.get("system_prompt", "")).strip()
    resolved_system_prompt = (
        render_prompt_template(inline_prompt)
        if inline_prompt
        else load_prompt_file(
            resolved_root,
            prompt_file,
            default_rel_path=DEFAULT_LOOKUP_PROMPT_REL_PATH,
        )
    )

    active_provider = (
        os.environ.get("LLM_PROVIDER", "").strip()
        or secrets.get("LLM_PROVIDER", "").strip()
        or str(llm_raw.get("provider", LlmConfig.provider)).strip()
    ).lower()

    raw_providers = llm_raw.get("providers")
    parsed_providers: dict[str, LlmProviderConfig] = {}
    if raw_providers is not None:
        if not isinstance(raw_providers, dict):
            raise ConfigError("配置文件 [llm.providers] 必须为表结构。")
        for raw_name, raw_cfg in raw_providers.items():
            if not isinstance(raw_cfg, dict):
                raise ConfigError(f"配置文件 [llm.providers.{raw_name}] 必须为表结构。")
            pname = str(raw_name).strip().lower()
            if not pname:
                raise ConfigError("llm.providers 中存在空的供应商名称。")
            p_base_url = str(raw_cfg.get("base_url", "")).strip()
            p_model = str(raw_cfg.get("model", "")).strip()
            if not p_base_url:
                raise ConfigError(f"配置文件 [llm.providers.{pname}] 缺少 base_url。")
            if not p_model:
                raise ConfigError(f"配置文件 [llm.providers.{pname}] 缺少 model。")
            p_api_key_env = str(raw_cfg.get("api_key_env", "")).strip()
            p_extra_body = raw_cfg.get("extra_body", {})
            if p_extra_body is None:
                p_extra_body = {}
            if not isinstance(p_extra_body, dict):
                raise ConfigError(f"配置文件 [llm.providers.{pname}].extra_body 必须为表结构。")
            p_supports_json = bool(raw_cfg.get("supports_json_mode", True))
            parsed_providers[pname] = LlmProviderConfig(
                name=pname,
                base_url=p_base_url,
                model=p_model,
                api_key_env=p_api_key_env,
                extra_body=dict(p_extra_body),
                supports_json_mode=p_supports_json,
            )

    if parsed_providers:
        if active_provider not in parsed_providers:
            available = ", ".join(sorted(parsed_providers))
            raise ConfigError(
                f"未找到大模型供应商 '{active_provider}' 的配置，可用供应商: {available}"
            )
        selected_profile = parsed_providers[active_provider]
        resolved_base_url = selected_profile.base_url
        resolved_model = selected_profile.model
        resolved_api_key_env = selected_profile.api_key_env
        resolved_extra_body = selected_profile.extra_body
        resolved_supports_json = selected_profile.supports_json_mode
    else:
        flat_extra_body = llm_raw.get("extra_body", {})
        if flat_extra_body is None:
            flat_extra_body = {}
        if not isinstance(flat_extra_body, dict):
            raise ConfigError("配置文件 [llm].extra_body 必须为表结构。")
        resolved_base_url = str(llm_raw.get("base_url", LlmConfig.base_url))
        resolved_model = str(llm_raw.get("model", LlmConfig.model))
        resolved_api_key_env = str(llm_raw.get("api_key_env", "")).strip()
        resolved_extra_body = dict(flat_extra_body)
        resolved_supports_json = bool(llm_raw.get("supports_json_mode", True))

    llm = LlmConfig(
        provider=active_provider,
        base_url=resolved_base_url,
        model=resolved_model,
        timeout_seconds=float(llm_raw.get("timeout_seconds", LlmConfig.timeout_seconds)),
        temperature=float(llm_raw.get("temperature", LlmConfig.temperature)),
        max_tokens=int(llm_raw.get("max_tokens", LlmConfig.max_tokens)),
        prompt_file=prompt_file,
        system_prompt=resolved_system_prompt,
        api_key_env=resolved_api_key_env,
        extra_body=resolved_extra_body,
        supports_json_mode=resolved_supports_json,
        providers=parsed_providers,
    )

    speech = SpeechConfig(
        engine=str(speech_raw.get("engine", SpeechConfig.engine)),
        fallback_engine=str(speech_raw.get("fallback_engine", SpeechConfig.fallback_engine)),
        default_accent=str(speech_raw.get("default_accent", SpeechConfig.default_accent)).lower(),
        default_speed=float(speech_raw.get("default_speed", SpeechConfig.default_speed)),
        lru_cache_size=int(speech_raw.get("lru_cache_size", SpeechConfig.lru_cache_size)),
        model_dir=str(speech_raw.get("model_dir", SpeechConfig.model_dir)),
        max_concurrency=int(speech_raw.get("max_concurrency", SpeechConfig.max_concurrency)),
        intra_op_threads=int(speech_raw.get("intra_op_threads", SpeechConfig.intra_op_threads)),
        request_timeout_seconds=float(
            speech_raw.get("request_timeout_seconds", SpeechConfig.request_timeout_seconds)
        ),
    )

    desktop = _resolve_platform_desktop_config(desktop_raw, platform_key=platform_key)

    server = ServerConfig(
        host=str(server_raw.get("host", ServerConfig.host)),
        port=int(server_raw.get("port", ServerConfig.port)),
    )

    audit_prompt_file = (
        str(grounding_raw.get("audit_prompt_file", DEFAULT_AUDIT_PROMPT_REL_PATH)).strip()
        or DEFAULT_AUDIT_PROMPT_REL_PATH
    )
    inline_audit_prompt = str(grounding_raw.get("audit_system_prompt", "")).strip()
    resolved_audit_prompt = (
        render_prompt_template(inline_audit_prompt)
        if inline_audit_prompt
        else load_prompt_file(
            resolved_root,
            audit_prompt_file,
            default_rel_path=DEFAULT_AUDIT_PROMPT_REL_PATH,
        )
    )

    grounding = GroundingConfig(
        enabled=bool(grounding_raw.get("enabled", GroundingConfig.enabled)),
        sources_file=str(
            grounding_raw.get("sources_file", GroundingConfig.sources_file)
        ).strip()
        or GroundingConfig.sources_file,
        audit_prompt_file=audit_prompt_file,
        audit_system_prompt=resolved_audit_prompt,
        timeout_seconds=float(
            grounding_raw.get("timeout_seconds", GroundingConfig.timeout_seconds)
        ),
        hallucination_countdown_seconds=int(
            grounding_raw.get(
                "hallucination_countdown_seconds",
                GroundingConfig.hallucination_countdown_seconds,
            )
        ),
        audit_temperature=float(
            grounding_raw.get("audit_temperature", GroundingConfig.audit_temperature)
        ),
        audit_max_tokens=int(
            grounding_raw.get("audit_max_tokens", GroundingConfig.audit_max_tokens)
        ),
    )
    grounding_sources = _read_grounding_sources(resolved_root, grounding.sources_file)

    app_config = AppConfig(
        project_root=resolved_root,
        llm=llm,
        speech=speech,
        desktop=desktop,
        server=server,
        grounding=grounding,
        grounding_sources=grounding_sources,
        secrets=secrets,
    )
    _validate_config(app_config, require_api_key=require_api_key)
    return app_config
