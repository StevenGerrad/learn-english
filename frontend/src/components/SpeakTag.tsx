import type { ReactNode } from "react";
import { Loader2, Volume2 } from "lucide-react";
import type { Accent, SpeechPlaybackState } from "../types/card";

interface SpeakTagProps {
  /** 标签属性中的标准英文文本（供 TTS 朗读，不含音标符号） */
  text?: string;
  /** 标签指定的口音（缺省时使用卡片全局默认口音） */
  accent?: string;
  /** 当前卡片默认口音 */
  defaultAccent: Accent;
  /** 当前活跃（加载中或播放中）的文本 */
  activeText: string | null;
  /** 当前朗读状态机状态 */
  speechState: SpeechPlaybackState;
  /** 点击触发朗读的回调函数 */
  onSpeak: (text: string, accent: Accent) => void;
  /** 是否允许选中标签内文本（左侧主屏允许，右侧延伸子屏禁止以阻断二次递归） */
  allowSelection?: boolean;
  /** 标签内部嵌套的 Markdown 渲染内容 */
  children?: ReactNode;
}

/**
 * 将自定义 `<speak text="..." accent="...">...</speak>` 标签渲染为可点击朗读的内联交互组件。
 */
export function SpeakTag({
  text,
  accent,
  defaultAccent,
  activeText,
  speechState,
  onSpeak,
  allowSelection = true,
  children,
}: SpeakTagProps) {
  const resolvedText = (text ?? "").trim();
  const resolvedAccent: Accent =
    accent === "uk" || accent === "us" ? accent : defaultAccent;
  const isCurrent = Boolean(resolvedText) && activeText === resolvedText;
  const isLoading = isCurrent && speechState === "loading";
  const isPlaying = isCurrent && speechState === "playing";

  if (!resolvedText) {
    return <span>{children}</span>;
  }

  return (
    <button
      type="button"
      onClick={() => onSpeak(resolvedText, resolvedAccent)}
      title={`点击朗读 (${resolvedAccent.toUpperCase()}): ${resolvedText}`}
      className={[
        "group inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-left align-baseline transition-colors",
        "border cursor-pointer",
        allowSelection ? "select-text" : "select-none",
        isPlaying || isLoading
          ? "border-indigo-400 bg-indigo-50 text-indigo-800 shadow-xs"
          : "border-slate-200/80 bg-slate-50/90 text-slate-800 hover:border-indigo-300 hover:bg-indigo-50/60",
      ].join(" ")}
    >
      {isLoading ? (
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-indigo-600" />
      ) : (
        <Volume2
          className={[
            "h-3.5 w-3.5 shrink-0 transition-transform",
            isPlaying
              ? "text-indigo-600 scale-110 animate-pulse"
              : "text-slate-400 group-hover:text-indigo-500",
          ].join(" ")}
        />
      )}
      <span className="leading-snug">{children}</span>
    </button>
  );
}
