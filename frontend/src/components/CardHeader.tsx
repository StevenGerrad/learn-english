import { useState, type FormEvent } from "react";
import { RotateCcw, Search, Sparkles, Type } from "lucide-react";
import type { Accent, CardPreferences, MockCardSample } from "../types/card";

interface CardHeaderProps {
  /** 可选 Mock 示例列表 */
  samples: MockCardSample[];
  /** 当前选中的示例 ID（实时查词模式时为 null） */
  selectedSampleId: string | null;
  /** 切换示例回调 */
  onSelectSample: (sampleId: string) => void;
  /** 提交实时划词查询 */
  onLookupText: (text: string) => void;
  /** 重播当前流式生成动画或重新查询 */
  onReplay: () => void;
  /** 当前是否连接到本地后端 */
  backendOnline: boolean;
  /** 后端是否已配置 DeepSeek API 密钥 */
  apiKeyConfigured: boolean;
  /** 快捷键提示文案 */
  hotkeyLabel: string;
  /** 当前界面偏好 */
  preferences: CardPreferences;
  /** 更新偏好设置 */
  onChangePreferences: (next: CardPreferences) => void;
}

/** 预设宽度档位（紧凑 / 标准 / 宽屏阅读） */
const WIDTH_PRESETS = [420, 500, 620];

/**
 * 悬浮学习卡片顶部工具栏：支持直接输入查词、切换演示示例、重播流式渲染、调节字号/宽度及切换 US/UK 口音。
 */
export function CardHeader({
  samples,
  selectedSampleId,
  onSelectSample,
  onLookupText,
  onReplay,
  backendOnline,
  apiKeyConfigured,
  hotkeyLabel,
  preferences,
  onChangePreferences,
}: CardHeaderProps) {
  const [inputText, setInputText] = useState<string>("");

  const adjustFontSize = (delta: number) => {
    const nextSize = Math.min(22, Math.max(12, preferences.fontSize + delta));
    onChangePreferences({ ...preferences, fontSize: nextSize });
  };

  const cycleWidth = () => {
    const currentIdx = WIDTH_PRESETS.indexOf(preferences.cardWidth);
    const nextWidth = WIDTH_PRESETS[(currentIdx + 1) % WIDTH_PRESETS.length];
    onChangePreferences({ ...preferences, cardWidth: nextWidth });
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
    <header className="border-b border-slate-200/80 bg-slate-50/90 px-4 py-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-indigo-600 text-white shadow-xs">
            <Sparkles className="h-3.5 w-3.5" />
          </span>
          <span className="text-xs font-semibold tracking-wide text-slate-800">
            learn-english
          </span>
          <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[11px] font-medium uppercase text-indigo-700">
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
                ? "Live"
                : "需配 Key"
              : "Demo"}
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

          {/* 卡片宽度循环切换 */}
          <button
            type="button"
            onClick={cycleWidth}
            title={`切换卡片宽度（当前 ${preferences.cardWidth}px）`}
            className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-1 text-xs text-slate-600 hover:bg-slate-200/70 hover:text-slate-900"
          >
            <Type className="h-3.5 w-3.5" />
            <span>{preferences.cardWidth}</span>
          </button>

          {/* 重播 / 重新查询 */}
          <button
            type="button"
            onClick={onReplay}
            title="重新生成"
            className="cursor-pointer rounded p-1.5 text-slate-600 hover:bg-slate-200/70 hover:text-slate-900"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* 手动输入查词栏 */}
      <form onSubmit={handleSubmit} className="mt-2 flex items-center gap-1.5">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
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

      {/* 示例快速切换栏 */}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {samples.map((sample) => {
          const active = sample.id === selectedSampleId;
          return (
            <button
              key={sample.id}
              type="button"
              onClick={() => onSelectSample(sample.id)}
              className={[
                "cursor-pointer rounded-full px-2.5 py-0.5 text-xs font-medium transition-colors",
                active
                  ? "bg-slate-900 text-white"
                  : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100",
              ].join(" ")}
            >
              {sample.label}
            </button>
          );
        })}
      </div>
    </header>
  );
}
