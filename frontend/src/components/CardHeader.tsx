import { useEffect, useRef, useState, type FormEvent } from "react";
import { Pin, PinOff, RotateCcw, Search, Sparkles, X } from "lucide-react";
import type { Accent, CardPreferences } from "../types/card";

interface CardHeaderProps {
  /** 提交实时划词查询 */
  onLookupText: (text: string) => void;
  /** 重新查询当前内容 */
  onReplay: () => void;
  /** 是否存在当前可重查的文本 */
  canReplay: boolean;
  /** 当前是否连接到本地后端 */
  backendOnline: boolean;
  /** 后端是否已配置 DeepSeek API 密钥 */
  apiKeyConfigured: boolean;
  /** 快捷键提示文案 */
  hotkeyLabel: string;
  /** 全局热键是否成功注册 */
  hotkeyActive: boolean;
  /** 窗口是否置顶 */
  isPinned: boolean;
  /** 切换置顶状态 */
  onTogglePin: () => void;
  /** 隐藏窗口至托盘 */
  onHideWindow: () => void;
  /** 当前界面偏好 */
  preferences: CardPreferences;
  /** 更新偏好设置 */
  onChangePreferences: (next: CardPreferences) => void;
}

/**
 * 无边框悬浮卡片顶部栏：支持拖拽移动窗口、置顶开关、隐藏到托盘及直接输入查词。
 */
export function CardHeader({
  onLookupText,
  onReplay,
  canReplay,
  backendOnline,
  apiKeyConfigured,
  hotkeyLabel,
  hotkeyActive,
  isPinned,
  onTogglePin,
  onHideWindow,
  preferences,
  onChangePreferences,
}: CardHeaderProps) {
  const [inputText, setInputText] = useState<string>("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const isMac =
    typeof navigator !== "undefined" &&
    /mac/i.test(navigator.userAgent || navigator.platform || "");
  const launcherName = isMac ? "launch.command" : "launch.vbs";
  const trayLabel = isMac ? "顶部菜单栏" : "系统托盘";

  useEffect(() => {
    const onFocusInput = () => {
      inputRef.current?.focus();
    };
    window.addEventListener("learn-english:focus-input", onFocusInput);
    return () => {
      window.removeEventListener("learn-english:focus-input", onFocusInput);
    };
  }, []);

  const adjustFontSize = (delta: number) => {
    const nextSize = Math.min(22, Math.max(10, preferences.fontSize + delta));
    onChangePreferences({ ...preferences, fontSize: nextSize });
  };

  const toggleAccent = (accent: Accent) => {
    onChangePreferences({ ...preferences, accent });
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = inputText.trim();
    if (!trimmed) {
      return;
    }
    onLookupText(trimmed);
  };

  return (
    <header className="shrink-0 border-b border-slate-200/80 bg-slate-50/95 px-4 py-2.5">
      {/* 顶部标题栏开启 pywebview-drag-region，按住空白处即可拖拽无边框窗口 */}
      <div className="pywebview-drag-region flex select-none items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-indigo-600 text-white shadow-xs">
            <Sparkles className="h-3.5 w-3.5" />
          </span>
          <span className="text-xs font-semibold tracking-wide text-slate-800">
            learn-english
          </span>
          <span
            className={[
              "rounded px-1.5 py-0.5 text-[11px] font-medium",
              hotkeyActive
                ? "bg-indigo-50 text-indigo-700"
                : "bg-rose-50 text-rose-700 line-through",
            ].join(" ")}
            title={
              hotkeyActive
                ? `全局热键 ${hotkeyLabel} 已启用`
                : `全局热键注册失败，请检查热键占用并重新运行 ${launcherName}`
            }
          >
            {hotkeyLabel}
          </span>
          <span
            className={[
              "rounded px-1.5 py-0.5 text-[10px] font-medium",
              backendOnline
                ? apiKeyConfigured
                  ? "bg-emerald-50 text-emerald-700"
                  : "bg-amber-50 text-amber-700"
                : "bg-slate-200/70 text-slate-600",
            ].join(" ")}
          >
            {backendOnline
              ? apiKeyConfigured
                ? "就绪"
                : "需配 Key"
              : "离线"}
          </span>
        </div>

        <div className="flex items-center gap-1">
          {/* 口音切换 */}
          <div className="mr-1 inline-flex rounded-md border border-slate-200 bg-white p-0.5 text-[11px] font-medium">
            {(["us", "uk"] as const).map((accent) => (
              <button
                key={accent}
                type="button"
                onClick={() => toggleAccent(accent)}
                className={[
                  "cursor-pointer rounded px-1.5 py-0.5 uppercase transition-colors",
                  preferences.accent === accent
                    ? "bg-indigo-600 text-white"
                    : "text-slate-600 hover:text-slate-900",
                ].join(" ")}
              >
                {accent}
              </button>
            ))}
          </div>

          {/* 字号微调 */}
          <button
            type="button"
            onClick={() => adjustFontSize(-1)}
            title="减小字号"
            className="cursor-pointer rounded px-1.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-200/70 hover:text-slate-900"
          >
            A-
          </button>
          <button
            type="button"
            onClick={() => adjustFontSize(1)}
            title="增大字号"
            className="cursor-pointer rounded px-1.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-200/70 hover:text-slate-900"
          >
            A+
          </button>

          {/* 重新查询 */}
          <button
            type="button"
            onClick={onReplay}
            disabled={!canReplay}
            title="重新生成"
            className="cursor-pointer rounded p-1.5 text-slate-600 hover:bg-slate-200/70 hover:text-slate-900 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>

          {/* 固定开关（未固定时点击卡片外部自动收起） */}
          <button
            type="button"
            onClick={onTogglePin}
            title={
              isPinned
                ? "已固定（点击恢复：点外部自动收起）"
                : "点击固定卡片（当前点外部自动收起）"
            }
            className={[
              "cursor-pointer rounded p-1.5 transition-colors",
              isPinned
                ? "bg-indigo-50 text-indigo-600 hover:bg-indigo-100"
                : "text-slate-500 hover:bg-slate-200/70 hover:text-slate-900",
            ].join(" ")}
          >
            {isPinned ? (
              <Pin className="h-3.5 w-3.5" />
            ) : (
              <PinOff className="h-3.5 w-3.5" />
            )}
          </button>

          {/* 隐藏到托盘/菜单栏 */}
          <button
            type="button"
            onClick={onHideWindow}
            title={`隐藏到${trayLabel} (Esc)`}
            className="cursor-pointer rounded p-1.5 text-slate-500 hover:bg-rose-50 hover:text-rose-600"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* 手动输入查词栏 */}
      <form onSubmit={handleSubmit} className="mt-2 flex items-center gap-1.5">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            ref={inputRef}
            type="text"
            value={inputText}
            onChange={(event) => setInputText(event.target.value)}
            placeholder="输入英文单词或整句，按 Enter 实时解析..."
            className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pr-3 pl-8 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-400 focus:outline-none"
          />
        </div>
        <button
          type="submit"
          className="cursor-pointer rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-indigo-700"
        >
          解析
        </button>
      </form>
    </header>
  );
}
