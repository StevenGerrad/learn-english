"""自定义卡片标签协议的单一事实来源（Single Source of Truth）。

集中定义提示词生成、后端流式预热解析与前端自定义组件渲染共同遵守的
自定义 XML 标签名称、属性契约与合法取值范围，避免多处硬编码失步。
"""

from __future__ import annotations

from dataclasses import dataclass

#: 语音交互标签名称
SPEAK_TAG_NAME = "speak"

#: 语音标签必填属性：送往 TTS 引擎的标准英文单词或完整句子（不含音标）
SPEAK_ATTR_TEXT = "text"

#: 语音标签可选属性：朗读口音标识（``us`` 或 ``uk``）
SPEAK_ATTR_ACCENT = "accent"

#: 支持的朗读口音枚举
VALID_ACCENTS: tuple[str, ...] = ("us", "uk")

#: 词汇层级徽章标签名称（与学习计划阶段 1-3 耦合）
TIER_TAG_NAME = "tier"

#: 词汇层级标签必填属性：层级枚举值（``"1"``、``"2"`` 或 ``"3"``）
TIER_ATTR_LEVEL = "level"

#: 支持的词汇层级枚举
VALID_TIER_LEVELS: tuple[str, ...] = ("1", "2", "3")


@dataclass(frozen=True)
class TagSpec:
    """单个自定义 Markdown 扩展标签的规范描述。"""

    #: 标签名（需与前端 ``CardViewer`` 组件映射表键名一一对应）
    name: str
    #: 必填属性名元组
    required_attrs: tuple[str, ...]
    #: 可选属性名元组
    optional_attrs: tuple[str, ...]
    #: 标签语义与使用约束的中文说明（用于自动拼装系统提示词）
    description: str
    #: 供大模型参考的标签用法示例
    example: str


#: 当前系统已注册的全部自定义标签规范
REGISTERED_TAGS: tuple[TagSpec, ...] = (
    TagSpec(
        name=SPEAK_TAG_NAME,
        required_attrs=(SPEAK_ATTR_TEXT,),
        optional_attrs=(SPEAK_ATTR_ACCENT,),
        description=(
            f"凡是需要支持点击发音的英文单词、音标组合、同族词或完整英文例句，"
            f"必须使用 <{SPEAK_TAG_NAME} {SPEAK_ATTR_TEXT}=\"标准英文文本\" "
            f"{SPEAK_ATTR_ACCENT}=\"us|uk\">显示内容</{SPEAK_TAG_NAME}> 包裹；"
            f"其中 {SPEAK_ATTR_TEXT} 属性只放纯英文单词或完整英文句子（不要放音标符号）。"
        ),
        example=(
            f'<{SPEAK_TAG_NAME} {SPEAK_ATTR_TEXT}="remedial" {SPEAK_ATTR_ACCENT}="us">'
            f"**remedial** `/rɪˈmiː.di.əl/`</{SPEAK_TAG_NAME}>"
        ),
    ),
    TagSpec(
        name=TIER_TAG_NAME,
        required_attrs=(TIER_ATTR_LEVEL,),
        optional_attrs=(),
        description=(
            f"单词或短语标题末尾必须使用 <{TIER_TAG_NAME} {TIER_ATTR_LEVEL}=\"1|2|3\">"
            f"Tier X</{TIER_TAG_NAME}> 标注该词在三层词汇体系中的层级（与学习阶段 1-3 耦合）："
            f"level=\"1\" 表示日耳曼底层生活核心词，level=\"2\" 表示古法语/商务通用词，"
            f"level=\"3\" 表示拉丁/希腊学术及行业专业词；严禁直接用反引号写 `Tier X`。"
        ),
        example=f'<{TIER_TAG_NAME} {TIER_ATTR_LEVEL}="2">Tier 2</{TIER_TAG_NAME}>',
    ),
)


def get_supported_tag_names() -> tuple[str, ...]:
    """返回当前已注册的所有自定义标签名称元组。

    :returns: 标签名称元组，例如 ``("speak", "tier")``。
    """
    return tuple(spec.name for spec in REGISTERED_TAGS)


def render_prompt_tag_rules() -> str:
    """根据已注册的标签规范自动渲染注入系统提示词的格式约定文本。

    :returns: 包含所有已注册标签语法说明与示例的中文提示词片段。
    """
    lines = ["自定义交互标签约定（必须严格遵守）："]
    for idx, spec in enumerate(REGISTERED_TAGS, start=1):
        lines.append(f"{idx}. `<{spec.name}>`：{spec.description}")
        lines.append(f"   示例：{spec.example}")
    return "\n".join(lines)
