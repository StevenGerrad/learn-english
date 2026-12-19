import { useCallback, useRef, useState, type ReactNode } from "react";
import { Info } from "lucide-react";

type TierLevel = "1" | "2" | "3";
type TooltipAlign = "left" | "center" | "right";

interface TierMeta {
  /** 徽章默认显示文本 */
  label: string;
  /** 悬停卡片标题 */
  title: string;
  /** 对应学习阶段标签 */
  stageTag: string;
  /** 悬停卡片正文说明 */
  description: string;
  /** 徽章配色样式 */
  badgeClass: string;
  /** 悬停卡片角标配色 */
  accentTextClass: string;
}

/** 三层词汇体系与个人学习计划（阶段 1-3）耦合的枚举元数据 */
const TIER_METADATA: Record<TierLevel, TierMeta> = {
  "1": {
    label: "Tier 1",
    title: "Tier 1 · 日耳曼底层生活核心词",
    stageTag: "学习阶段 1 · 底层激活",
    description:
      "占日常对话约 92% 的 1–2 音节基础词。切忌硬凑拉丁词根，核心攻克短语动词、地道高频搭配与口语连读弱读。",
    badgeClass:
      "border-emerald-200 bg-emerald-50 text-emerald-700 hover:border-emerald-300 hover:bg-emerald-100/70",
    accentTextClass: "text-emerald-300",
  },
  "2": {
    label: "Tier 2",
    title: "Tier 2 · 古法语 / 商务通用词",
    stageTag: "学习阶段 2 · 语境与演变",
    description:
      "职场邮件、产品沟通与外刊阅读的核心词。用熟词锚定词素，顺着语义演变画面理解多义项，配合近义辨析与商务搭配。",
    badgeClass:
      "border-indigo-200 bg-indigo-50 text-indigo-700 hover:border-indigo-300 hover:bg-indigo-100/70",
    accentTextClass: "text-indigo-300",
  },
  "3": {
    label: "Tier 3",
    title: "Tier 3 · 拉丁/希腊学术与行业长词",
    stageTag: "学习阶段 3 · 同族词矩阵",
    description:
      "技术文档、硬件规范与专业论文中的长难词。用 SWI 词素加法 + 熟词锚点拆解构词逻辑，顺藤摸瓜批量收割同族词。",
    badgeClass:
      "border-violet-200 bg-violet-50 text-violet-700 hover:border-violet-300 hover:bg-violet-100/70",
    accentTextClass: "text-violet-300",
  },
};

interface TierBadgeProps {
  /** 标签属性中的层级值（`"1"` | `"2"` | `"3"`） */
  level?: string;
  /** 标签内部文本 */
  children?: ReactNode;
}

/** 将模型输出的 level 属性容错归一化为标准三层枚举 */
function normalizeTierLevel(raw?: string): TierLevel | null {
  if (!raw) {
    return null;
  }
  const match = raw.trim().match(/[123]/);
  if (!match) {
    return null;
  }
  return match[0] as TierLevel;
}

/**
 * 将自定义 `<tier level="1|2|3">Tier X</tier>` 标签渲染为带 `i` 悬停解释的枚举徽章组件。
 */
export function TierBadge({ level, children }: TierBadgeProps) {
  const resolvedLevel = normalizeTierLevel(level);
  const [open, setOpen] = useState(false);
  const [align, setAlign] = useState<TooltipAlign>("center");
  const anchorRef = useRef<HTMLSpanElement | null>(null);

  const updateTooltipAlign = useCallback(() => {
    const el = anchorRef.current;
    if (!el) {
      return;
    }
    const rect = el.getBoundingClientRect();
    const viewportWidth = window.innerWidth;
    const tooltipHalfWidth = 136;

    if (rect.left + rect.width / 2 < tooltipHalfWidth + 12) {
      setAlign("left");
    } else if (viewportWidth - (rect.left + rect.width / 2) < tooltipHalfWidth + 12) {
      setAlign("right");
    } else {
      setAlign("center");
    }
  }, []);

  if (!resolvedLevel) {
    return (
      <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[0.76em] font-medium text-slate-600">
        {children ?? "Tier"}
      </span>
    );
  }

  const meta = TIER_METADATA[resolvedLevel];
  const alignClass =
    align === "left"
      ? "left-0"
      : align === "right"
        ? "right-0"
        : "left-1/2 -translate-x-1/2";

  return (
    <span
      ref={anchorRef}
      className="relative inline-flex items-center align-middle"
      onMouseEnter={() => {
        updateTooltipAlign();
        setOpen(true);
      }}
      onMouseLeave={() => setOpen(false)}
    >
      <span
        tabIndex={0}
        role="button"
        aria-label={`${meta.title}：${meta.description}`}
        onFocus={() => {
          updateTooltipAlign();
          setOpen(true);
        }}
        onBlur={() => setOpen(false)}
        className={[
          "inline-flex cursor-help items-center gap-1 rounded-full border px-2 py-0.5",
          "text-[0.75em] font-medium leading-tight transition-colors select-none outline-none",
          "focus-visible:ring-2 focus-visible:ring-indigo-400/60",
          meta.badgeClass,
        ].join(" ")}
      >
        <span>{children || meta.label}</span>
        <Info className="h-3 w-3 shrink-0 opacity-80" aria-hidden="true" />
      </span>

      {open && (
        <span
          role="tooltip"
          className={[
            "pointer-events-none absolute top-full z-50 mt-1.5 block w-64",
            "rounded-lg border border-slate-700/90 bg-slate-900/95 p-2.5",
            "text-left text-[12px] font-normal leading-relaxed text-slate-100 shadow-lg",
            alignClass,
          ].join(" ")}
        >
          <span className={["block font-semibold", meta.accentTextClass].join(" ")}>
            {meta.title}
          </span>
          <span className="mt-0.5 block text-[11px] text-slate-400">
            {meta.stageTag}
          </span>
          <span className="mt-1.5 block text-slate-200">{meta.description}</span>
        </span>
      )}
    </span>
  );
}
