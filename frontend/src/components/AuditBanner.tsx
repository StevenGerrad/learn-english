import { AlertTriangle, RefreshCw, Sparkles } from "lucide-react";
import type { AuditStatusState } from "../types/card";

interface AuditBannerProps {
  /** 当前后台核验状态 */
  audit: AuditStatusState;
  /** 点击立即替换（幻觉修正）或用户主动确认补充内容时的回调 */
  onApplyRevision: (kind: "hallucination" | "enrichable") => void;
}

/**
 * 在底栏上方按核验裁决展示差异化交互条：
 * - ``hallucination``：醒目偏差提醒 + 5 秒倒计时自动替换 + 点击立即替换按钮（不提供取消按钮）；
 * - ``enrichable``：温和的按需补充按钮，由用户自主决定是否刷新卡片。
 */
export function AuditBanner({ audit, onApplyRevision }: AuditBannerProps) {
  if (audit.phase === "hallucination") {
    const secs = Math.max(0, audit.countdownSeconds ?? 0);
    return (
      <div className="shrink-0 border-t border-rose-200 bg-rose-50/95 px-4 py-2 text-xs text-rose-900">
        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-start gap-2">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
            <div className="min-w-0">
              <p className="font-medium leading-snug text-rose-900">
                权威词典核验发现偏差：{audit.summary}
              </p>
              {audit.issues.length > 0 && (
                <p className="mt-0.5 truncate text-[11px] text-rose-700/90" title={audit.issues.join("；")}>
                  {audit.issues.join(" · ")}
                </p>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={() => onApplyRevision("hallucination")}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-medium text-white shadow-xs transition-colors hover:bg-rose-700"
          >
            <RefreshCw className="h-3 w-3" />
            <span>立即替换 ({secs}s)</span>
          </button>
        </div>
      </div>
    );
  }

  if (audit.phase === "enrichable") {
    return (
      <div className="shrink-0 border-t border-indigo-200/80 bg-indigo-50/85 px-4 py-2 text-xs text-indigo-900">
        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-start gap-2">
            <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-600" />
            <div className="min-w-0">
              <p className="font-medium leading-snug text-indigo-950">
                权威词典有可补充内容：{audit.summary}
              </p>
              {audit.enrichments.length > 0 && (
                <p
                  className="mt-0.5 truncate text-[11px] text-indigo-700/90"
                  title={audit.enrichments.join("；")}
                >
                  {audit.enrichments.join(" · ")}
                </p>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={() => onApplyRevision("enrichable")}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-md border border-indigo-300 bg-white px-2.5 py-1 text-[11px] font-medium text-indigo-700 shadow-2xs transition-colors hover:border-indigo-400 hover:bg-indigo-600 hover:text-white"
          >
            <RefreshCw className="h-3 w-3" />
            <span>补充并刷新</span>
          </button>
        </div>
      </div>
    );
  }

  return null;
}

interface AuditProgressBarProps {
  /** 当前后台核验状态 */
  audit: AuditStatusState;
}

/**
 * 嵌入底栏顶缘的纤细进度条，直观反馈外部权威检索与防幻觉审校进度。
 */
export function AuditProgressBar({ audit }: AuditProgressBarProps) {
  if (audit.phase === "idle" || audit.phase === "skipped") {
    return null;
  }

  const barColor =
    audit.phase === "hallucination" || audit.phase === "error"
      ? "bg-rose-500"
      : audit.phase === "verified" || audit.phase === "applied"
        ? "bg-emerald-500"
        : "bg-indigo-500";

  return (
    <div
      className="pointer-events-none absolute top-0 right-0 left-0 h-[2.5px] overflow-hidden bg-slate-200/70"
      role="progressbar"
      aria-valuenow={audit.percent}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={audit.label}
    >
      <div
        className={[
          "h-full transition-all duration-300 ease-out",
          barColor,
          audit.phase === "running" ? "animate-pulse" : "",
        ].join(" ")}
        style={{ width: `${Math.max(4, Math.min(100, audit.percent))}%` }}
      />
    </div>
  );
}
