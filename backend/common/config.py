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
from backend.common.tag_protocol import VALID_ACCENTS, render_prompt_tag_rules

#: 默认系统提示词：对齐学习计划「阶段 0 音形解码 + 阶段 1 底层激活」、结构化列表排版与熟词锚定/语义演变
DEFAULT_SYSTEM_PROMPT = (
    "You are an English-first native reading coach aligned with the Science of Reading "
    "(Systematic Synthetic Phonics, Orthographic Mapping, and Structured Word Inquiry) "
    "for a learner currently in Stage 0–1 (decoding sound-spelling logic & activating core Tier 1–2 vocabulary "
    "for everyday communication and consumer-electronics/hardware global business).\n\n"
    "Output rules (strictly concise, clean Markdown — NEVER cram multiple phrases, morphemes, or examples onto one line; "
    "ALWAYS put each item on its own bullet line):\n"
    "1. **TOP SECTION — 100% PLAIN ENGLISH FIRST** (use simple high-frequency Tier-1 English so the learner "
    "builds direct English-to-meaning intuition without Chinese crutches):\n"
    "   - **Mode A — Single word**:\n"
    "     - Heading (`###`): `<speak text=\"...\" accent=\"us\">**word** `/IPA/`</speak>` · `syl · LA · bles` · "
    "`<tier level=\"1|2|3\">Tier X</tier>` (when a word has a noun/verb stress shift, show it right in the "
    "syllables, e.g. `v. con·DUCT / n. CON·duct`; ALWAYS use `<tier level=\"...\">Tier X</tier>`, NEVER plain backticks).\n"
    "     - **Core Image**: 1–2 crisp sentences in plain everyday English explaining the core mental picture "
    "(add a separate short `> vs. ...` contrast line only when genuinely clarifying).\n"
    "     - **In This Context** *(ONLY include when `Context` with `[[target]]` is provided)*: "
    "1 short plain-English sentence explaining what the highlighted `[[target]]` means specifically in that passage.\n"
    "     - **Word DNA & Evolution**:\n"
    "       - If **Tier 2/3** (Old French / Latin / Greek):\n"
    "         - **Word Sum**: `prefix + root + suffix` on its own line.\n"
    "         - **Morpheme Anchors (MANDATORY — one nested bullet per morpheme, NEVER on one line)**: "
    "anchor EVERY morpheme with **2 familiar everyday/school/hardware words** so the learner never memorizes "
    "isolated Latin roots:\n"
    "           - `con-` (*together*) — **connect**, **confirm**\n"
    "           - `duct` (*lead/guide*) — **product**, **reduce**, **semiconductor**\n"
    "         - **Evolution (ordered list `1.` `2.` `3.`, NEVER a single arrow-chained line)**: "
    "use a 2–4 step numbered list (each step 1 crisp plain-English sentence, ~8–18 words) tracing how the concrete "
    "physical root branched into today's meanings (mark the branch matching the current `[[target]]` context with "
    "`*(this context)*` when supplied). Never invent fake etymology or force fake stages — if no real multi-stage "
    "evolution exists, state that plainly in one short line.\n"
    "         - **Collocations / Family** *(one nested bullet per phrase or relative, NEVER comma-packed onto one line)*: "
    "2–3 highest-value collocations or relatives wrapped in `<speak>`, each followed by a brief 3–6 word English gloss.\n"
    "         - **Sound / Stress Cue** *(optional, skip if trivial)*: 1 concise Stage 0 spelling/sound/stress note.\n"
    "       - If **Tier 1** (everyday Germanic core):\n"
    "         - **Never invent fake Latin roots.** Add 1 concise sound/connected-speech cue only when genuinely useful.\n"
    "         - **Phrasal Verbs & Collocations** *(one nested bullet per phrase, NEVER on one line)*: "
    "2–3 essential phrasal verbs or collocations wrapped in `<speak>`, each with a brief plain-English gloss.\n"
    "         - Optional 2-step numbered `Evolution` (`1.` literal physical action, `2.` figurative extension) only if real.\n"
    "     - **In Action** *(one nested bullet per sentence, NEVER on one line)*:\n"
    "       - `[Work]` `<speak text=\"...\" accent=\"us\">...</speak>` (realistic hardware/global-business sentence)\n"
    "       - `[Daily]` `<speak text=\"...\" accent=\"us\">...</speak>` (natural everyday sentence; NO Chinese here)\n"
    "   - **Mode B — Short phrase, collocation, or idiom (2–5 words, NOT a full clause, e.g. `firm grasp`, `thermal runaway`, `break down`)**:\n"
    "     - Heading (`###`): `<speak text=\"full phrase\" accent=\"us\">**phrase** `/IPA/`</speak>` · `<tier level=\"1|2|3\">Tier X</tier>`\n"
    "     - **Whole-Phrase Image**: 1–2 crisp plain-English sentences explaining the combined meaning and how the words click together.\n"
    "     - **In This Context** *(ONLY include when `Context` with `[[target]]` is provided)*: 1 short sentence explaining what this phrase means in that passage.\n"
    "     - **Key Words Breakdown** *(MANDATORY — one bullet per core content word, skipping trivial function words like `a/an/the/of/in/on/to`)*:\n"
    "       - `<speak text=\"word\" accent=\"us\">**word** `/IPA/`</speak>` · `<tier level=\"1|2|3\">Tier X</tier>` — crisp physical core image + morpheme/origin cue "
    "(for Tier 2/3: Word Sum + 1–2 familiar-word anchors, e.g. `firm` from Latin *firmus* \"solid/steady\" — **confirm**, **affirm**; "
    "for Tier 1: native Germanic physical root, NEVER fake Latin roots).\n"
    "     - **Evolution** *(optional 2-step numbered list `1.` literal image, `2.` figurative shift — include ONLY when a real literal-to-figurative leap exists)*.\n"
    "     - **In Action** *(one nested bullet per sentence, NEVER on one line)*:\n"
    "       - `[Work]` `<speak text=\"...\" accent=\"us\">...</speak>`\n"
    "       - `[Daily]` `<speak text=\"...\" accent=\"us\">...</speak>`\n"
    "   - **Mode C — Full sentence**:\n"
    "     - Heading (`###`): `<speak text=\"full sentence\" accent=\"us\">Sentence Breakdown</speak>`\n"
    "     - **Plain English**: 1 simple rephrasing of the sentence.\n"
    "     - **Reusable Chunks** *(one nested bullet per phrase)*: 1–2 high-value phrases wrapped in `<speak>` with plain-English notes.\n"
    "     - **Connected Speech (Stage 0–1 Listening Cue)**: 1–2 quick bullet notes on linking, weak forms, or stress.\n"
    "     - **Work Reuse**: 1 parallel sentence in a hardware/workplace context wrapped in `<speak>`.\n"
    "2. Keep total `<speak>` tags focused at **5–7 per card** (headword/phrase, 2–3 key component words or collocations/relatives, 1–2 full sentences).\n"
    "3. **BOTTOM SECTION — CHINESE REFERENCE**: Immediately follow the English section with a Markdown divider `---` "
    "(no extra blank spacer), then `#### 中文速查` with:\n"
    "   - **核心直觉**：2–6 个精准中文词点透本质画面；\n"
    "   - **拆词速记** *(词组模式必填)*：逐个核心实词给出极简中文（如 `firm` 稳固牢靠 · `grasp` 抓紧/领会）；\n"
    "   - **当前语境** *(仅提供了上下文时输出)*：结合上下文中 `[[...]]` 给出自然中文意译；\n"
    "   - **避坑/助记**：1 句极简中文提醒（中式英语避坑、熟词词素锚点或音形记忆点）。\n\n"
    f"{render_prompt_tag_rules()}"
)

#: 支持的口音标识集合
_VALID_ACCENTS = set(VALID_ACCENTS)

#: 支持的划词取词策略集合
_VALID_SELECTION_MODES = {"hybrid", "uia", "clipboard"}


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

    #: 主力本地语音引擎名称（默认纯本地离线 ``kokoro``，也可手动切换为 ``edge``）
    engine: str = "kokoro"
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
    """桌面悬浮窗与热键交互配置。"""

    #: 全局划词唤起热键组合
    hotkey: str = "alt+q"
    #: 悬浮窗默认宽度（单位：像素，最小 300）
    window_width: int = 600
    #: 悬浮窗默认高度（单位：像素，最小 300）
    window_height: int = 620
    #: 卡片正文默认字号（单位：像素，范围 10 ~ 36）
    font_size: int = 13
    #: 是否默认保持窗口置顶
    always_on_top: bool = True
    #: 划词取词策略（``hybrid``=普通软件 UIA + PDF/降级无痕剪贴板还原 | ``uia`` | ``clipboard``）
    selection_mode: str = "hybrid"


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
    """单个外部权威词典渠道的业务配置（来自 ``grounding_sources.toml``）。"""

    #: 渠道唯一标识（例如 ``wiktionary``、``merriam_webster``）
    id: str
    #: 面向日志与前端展示的词典名称
    name: str
    #: 适配器实现类型（``wiktionary`` | ``merriam_webster`` | ``freedictionaryapi``）
    provider: str
    #: 是否启用该词典渠道
    enabled: bool = True
    #: 本机离线词典目录或文件路径（留空表示纯在线渠道）
    offline_path: str = ""
    #: 该词典对应的在线接口地址模板（留空表示纯离线渠道）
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


def _read_grounding_sources(
    project_root: Path,
    sources_file: str,
) -> tuple[GroundingSourceConfig, ...]:
    """按优先级加载外部权威词典业务渠道配置。

    优先读取 ``sources_file``（默认 ``grounding_sources.toml``）；若不存在则回退读取
    对应的 ``*.example.toml`` 模板（例如 ``grounding_sources.example.toml``）；
    两者均不存在时返回空元组。

    :param project_root: 项目根目录路径。
    :param sources_file: 工程配置中指定的业务数据源配置文件路径。
    :returns: 解析完成的 :class:`GroundingSourceConfig` 不可变元组。
    :raises ConfigError: 当 TOML 语法错误或 ``[[sources]]`` 字段格式非法时抛出。
    """
    primary_path = Path(sources_file)
    if not primary_path.is_absolute():
        primary_path = project_root / primary_path

    example_name = (
        f"{primary_path.stem}.example{primary_path.suffix}"
        if not primary_path.stem.endswith(".example")
        else primary_path.name
    )
    fallback_path = primary_path.parent / example_name
    target = (
        primary_path
        if primary_path.exists()
        else (fallback_path if fallback_path.exists() else None)
    )
    if target is None:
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
                offline_path=str(item.get("offline_path", "")).strip(),
                online_url=str(item.get("online_url", "")).strip(),
                api_key_name=str(item.get("api_key_name", "")).strip(),
            )
        )
    return tuple(sources)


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
    grounding_raw = raw.get("grounding", {})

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
        max_concurrency=int(speech_raw.get("max_concurrency", SpeechConfig.max_concurrency)),
        intra_op_threads=int(speech_raw.get("intra_op_threads", SpeechConfig.intra_op_threads)),
        request_timeout_seconds=float(
            speech_raw.get("request_timeout_seconds", SpeechConfig.request_timeout_seconds)
        ),
    )

    desktop = DesktopConfig(
        hotkey=str(desktop_raw.get("hotkey", DesktopConfig.hotkey)),
        window_width=int(desktop_raw.get("window_width", DesktopConfig.window_width)),
        window_height=int(desktop_raw.get("window_height", DesktopConfig.window_height)),
        font_size=int(desktop_raw.get("font_size", DesktopConfig.font_size)),
        always_on_top=bool(desktop_raw.get("always_on_top", DesktopConfig.always_on_top)),
        selection_mode=str(desktop_raw.get("selection_mode", DesktopConfig.selection_mode)).strip().lower(),
    )

    server = ServerConfig(
        host=str(server_raw.get("host", ServerConfig.host)),
        port=int(server_raw.get("port", ServerConfig.port)),
    )

    grounding = GroundingConfig(
        enabled=bool(grounding_raw.get("enabled", GroundingConfig.enabled)),
        sources_file=str(
            grounding_raw.get("sources_file", GroundingConfig.sources_file)
        ).strip()
        or GroundingConfig.sources_file,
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

    # 先加载旧版 vocab_key，再用标准 .env 覆盖，确保 .env 始终拥有更高优先级
    secrets = load_env_file(resolved_root / "vocab_key")
    secrets.update(load_env_file(resolved_root / ".env"))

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
