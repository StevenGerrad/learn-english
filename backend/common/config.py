"""项目配置与多密钥 ``.env`` 加载模块。

将非敏感用户偏好（``config.toml`` / ``config.example.toml``）与敏感密钥
（``.env`` / 环境变量，兼容旧版 ``vocab_key``）彻底分离，并在加载阶段完成边界校验。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import tomllib
from typing import Any

from backend.common.errors import ConfigError

#: 默认系统提示词：当配置文件未提供时作为兜底模板
DEFAULT_SYSTEM_PROMPT = (
    "你是一位专注于英语母语思维与词源拆解的学习助手。"
    "请针对用户选中的英文单词、短语或句子，输出精炼的 Markdown 笔记，"
    "并用 <speak text=\"标准英文文本\" accent=\"us\">显示内容</speak> 包裹需要朗读的英文词句。"
)

#: 支持的口音标识集合
_VALID_ACCENTS = {"us", "uk"}


@dataclass(frozen=True)
class LlmConfig:
    """大模型推理相关配置。"""

    #: 模型提供方标识（用于拼装 ``<PROVIDER>_API_KEY``，默认 ``deepseek``）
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
    #: 指导模型输出 Markdown 与 ``<speak>`` 标签的系统提示词
    system_prompt: str = DEFAULT_SYSTEM_PROMPT


@dataclass(frozen=True)
class SpeechConfig:
    """语音合成与内存缓存配置。"""

    #: 主力本地语音引擎名称（如 ``kokoro`` 或 ``edge``）
    engine: str = "kokoro"
    #: 主力引擎不可用时的兜底引擎名称
    fallback_engine: str = "edge"
    #: 默认朗读口音（``us`` 表示美音，``uk`` 表示英音）
    default_accent: str = "us"
    #: 默认朗读语速倍率（范围 ``0.5`` ~ ``2.0``）
    default_speed: float = 1.0
    #: 进程内存 LRU 音频缓存最大条数（0 表示不缓存）
    lru_cache_size: int = 64
    #: 本地 Kokoro ONNX 模型文件目录（相对项目根目录）
    model_dir: str = "models/kokoro"


@dataclass(frozen=True)
class DesktopConfig:
    """桌面悬浮窗与热键交互配置。"""

    #: 全局划词唤起热键组合
    hotkey: str = "alt+q"
    #: 悬浮窗默认宽度（单位：像素，最小 300）
    window_width: int = 480
    #: 悬浮窗默认高度（单位：像素，最小 300）
    window_height: int = 620
    #: 卡片正文默认字号（单位：像素，范围 10 ~ 36）
    font_size: int = 15
    #: 是否默认保持窗口置顶
    always_on_top: bool = True


@dataclass(frozen=True)
class ServerConfig:
    """本地 HTTP/SSE 服务监听配置。"""

    #: 本地服务绑定主机地址
    host: str = "127.0.0.1"
    #: 本地服务监听端口（范围 1 ~ 65535）
    port: int = 18765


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
        """返回当前 ``llm.provider`` 对应的标准密钥环境变量名。

        :returns: 形如 ``"DEEPSEEK_API_KEY"`` 或 ``"OPENAI_API_KEY"`` 的大写密钥名。
        """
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

    if llm.timeout_seconds <= 0:
        raise ConfigError("llm.timeout_seconds 必须大于 0。")
    if not (0.0 <= llm.temperature <= 2.0):
        raise ConfigError("llm.temperature 必须在 0.0 到 2.0 之间。")
    if llm.max_tokens <= 0:
        raise ConfigError("llm.max_tokens 必须大于 0。")

    if speech.default_accent not in _VALID_ACCENTS:
        raise ConfigError(f"speech.default_accent 必须为 {_VALID_ACCENTS} 之一。")
    if not (0.5 <= speech.default_speed <= 2.0):
        raise ConfigError("speech.default_speed 必须在 0.5 到 2.0 之间。")
    if speech.lru_cache_size < 0:
        raise ConfigError("speech.lru_cache_size 不能为负数。")

    if desktop.window_width < 300 or desktop.window_height < 300:
        raise ConfigError("desktop 窗口宽高不能小于 300 像素。")
    if not (10 <= desktop.font_size <= 36):
        raise ConfigError("desktop.font_size 必须在 10 到 36 之间。")

    if not (1 <= server.port <= 65535):
        raise ConfigError("server.port 必须在 1 到 65535 之间。")

    if require_api_key and not app_config.llm_api_key:
        key_name = app_config.llm_api_key_name
        raise ConfigError(f"未配置 {key_name}，请在项目根目录 .env 或环境变量中设置。")


def load_app_config(project_root: Path, *, require_api_key: bool = False) -> AppConfig:
    """加载并校验完整的项目配置与多密钥 ``.env`` 文件。

    配置加载优先级：
    1. 偏好配置：``config.toml`` > ``config.example.toml`` > 内置默认值；
    2. 敏感密钥：非空系统环境变量 > ``.env`` > 兼容旧版 ``vocab_key``。

    :param project_root: 项目根目录路径。
    :param require_api_key: 为 ``True`` 时，若当前提供方对应密钥缺失则立即报错。
    :returns: 经过校验的不可变 :class:`AppConfig` 实例。
    :raises ConfigError: 当配置文件格式错误、字段越界或必填密钥缺失时抛出。
    """
    resolved_root = project_root.resolve()
    raw = _read_toml_data(resolved_root)

    llm_raw = raw.get("llm", {})
    speech_raw = raw.get("speech", {})
    desktop_raw = raw.get("desktop", {})
    server_raw = raw.get("server", {})

    llm = LlmConfig(
        provider=str(llm_raw.get("provider", LlmConfig.provider)),
        base_url=str(llm_raw.get("base_url", LlmConfig.base_url)),
        model=str(llm_raw.get("model", LlmConfig.model)),
        timeout_seconds=float(llm_raw.get("timeout_seconds", LlmConfig.timeout_seconds)),
        temperature=float(llm_raw.get("temperature", LlmConfig.temperature)),
        max_tokens=int(llm_raw.get("max_tokens", LlmConfig.max_tokens)),
        system_prompt=str(llm_raw.get("system_prompt", DEFAULT_SYSTEM_PROMPT)).strip() or DEFAULT_SYSTEM_PROMPT,
    )

    speech = SpeechConfig(
        engine=str(speech_raw.get("engine", SpeechConfig.engine)),
        fallback_engine=str(speech_raw.get("fallback_engine", SpeechConfig.fallback_engine)),
        default_accent=str(speech_raw.get("default_accent", SpeechConfig.default_accent)).lower(),
        default_speed=float(speech_raw.get("default_speed", SpeechConfig.default_speed)),
        lru_cache_size=int(speech_raw.get("lru_cache_size", SpeechConfig.lru_cache_size)),
        model_dir=str(speech_raw.get("model_dir", SpeechConfig.model_dir)),
    )

    desktop = DesktopConfig(
        hotkey=str(desktop_raw.get("hotkey", DesktopConfig.hotkey)),
        window_width=int(desktop_raw.get("window_width", DesktopConfig.window_width)),
        window_height=int(desktop_raw.get("window_height", DesktopConfig.window_height)),
        font_size=int(desktop_raw.get("font_size", DesktopConfig.font_size)),
        always_on_top=bool(desktop_raw.get("always_on_top", DesktopConfig.always_on_top)),
    )

    server = ServerConfig(
        host=str(server_raw.get("host", ServerConfig.host)),
        port=int(server_raw.get("port", ServerConfig.port)),
    )

    # 先加载旧版 vocab_key，再用标准 .env 覆盖，确保 .env 始终拥有更高优先级
    secrets = load_env_file(resolved_root / "vocab_key")
    secrets.update(load_env_file(resolved_root / ".env"))

    app_config = AppConfig(
        project_root=resolved_root,
        llm=llm,
        speech=speech,
        desktop=desktop,
        server=server,
        secrets=secrets,
    )
    _validate_config(app_config, require_api_key=require_api_key)
    return app_config
