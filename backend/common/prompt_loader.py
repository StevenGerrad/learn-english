"""跨平台公开提示词资产加载模块（读取项目根目录 ``prompts/*.md`` 并注入统一自定义标签规范）。

提示词与运行期工程参数（``config.toml``）、本机敏感凭证（``.env``）、公开词典渠道（``grounding_sources.toml``）
四层解耦，便于独立演进多阶段、多场景提示词而无需在 Python 代码或 TOML 中重复硬编码。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from backend.common.errors import ConfigError
from backend.common.tag_protocol import render_prompt_tag_rules

#: 仓库源码根目录（用于在临时测试目录未拷贝 ``prompts/`` 时提供内置回退路径）
_REPO_ROOT = Path(__file__).resolve().parents[2]

#: 提示词模板中的自定义标签协议占位符
TAG_PROTOCOL_PLACEHOLDER = "{{TAG_PROTOCOL_RULES}}"

#: 默认首轮学习卡片系统提示词相对路径
DEFAULT_LOOKUP_PROMPT_REL_PATH = "prompts/lookup_card.md"

#: 默认次轮权威词典防幻觉审校提示词相对路径
DEFAULT_AUDIT_PROMPT_REL_PATH = "prompts/card_audit.md"


def render_prompt_template(raw_template: str) -> str:
    """将原始提示词 Markdown 模板渲染为最终发送给大模型的系统提示词。

    若模板包含 ``{{TAG_PROTOCOL_RULES}}`` 占位符，自动替换为 :mod:`backend.common.tag_protocol`
    中注册的最新标签规则。

    :param raw_template: 原始提示词模板文本。
    :returns: 完成占位符注入且去除首尾多余空白的系统提示词字符串。
    """
    cleaned = raw_template.strip()
    if not cleaned:
        return ""
    tag_rules = render_prompt_tag_rules()
    if TAG_PROTOCOL_PLACEHOLDER in cleaned:
        return cleaned.replace(TAG_PROTOCOL_PLACEHOLDER, tag_rules).strip()
    return cleaned


def load_prompt_file(
    project_root: Path,
    prompt_path_str: str,
    *,
    default_rel_path: str,
) -> str:
    """按给定路径读取并渲染提示词 Markdown 文件。

    加载优先级：
    1. ``project_root / prompt_path_str``（或显式绝对路径）；
    2. 当 ``prompt_path_str == default_rel_path`` 且目标目录下不存在（例如单元测试临时目录）时，
       回退读取源码仓库根目录 ``_REPO_ROOT / default_rel_path``。

    :param project_root: 当前运行项目根目录。
    :param prompt_path_str: 配置指定的提示词相对或绝对路径。
    :param default_rel_path: 该业务场景对应的标准默认相对路径。
    :returns: 渲染完毕的非空系统提示词字符串。
    :raises ConfigError: 当提示词文件不存在、为空或无法解码时抛出。
    """
    candidate = Path(prompt_path_str)
    if not candidate.is_absolute():
        candidate = project_root / candidate

    if not candidate.is_file() and prompt_path_str.strip() == default_rel_path:
        fallback = _REPO_ROOT / default_rel_path
        if fallback.is_file():
            candidate = fallback

    if not candidate.is_file():
        raise ConfigError(f"未找到提示词文件: {candidate}")

    try:
        raw = candidate.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"读取提示词文件失败: {candidate}") from exc

    rendered = render_prompt_template(raw)
    if not rendered:
        raise ConfigError(f"提示词文件内容不能为空: {candidate}")
    return rendered


@lru_cache(maxsize=1)
def load_default_lookup_prompt() -> str:
    """加载仓库内置的默认首轮划词学习卡片系统提示词。

    :returns: 注入统一标签规则后的默认学习卡片提示词。
    """
    return load_prompt_file(
        _REPO_ROOT,
        DEFAULT_LOOKUP_PROMPT_REL_PATH,
        default_rel_path=DEFAULT_LOOKUP_PROMPT_REL_PATH,
    )


@lru_cache(maxsize=1)
def load_default_audit_prompt() -> str:
    """加载仓库内置的默认次轮权威词典防幻觉审校系统提示词。

    :returns: 注入统一标签规则后的默认审校提示词。
    """
    return load_prompt_file(
        _REPO_ROOT,
        DEFAULT_AUDIT_PROMPT_REL_PATH,
        default_rel_path=DEFAULT_AUDIT_PROMPT_REL_PATH,
    )
