import { createContext, useContext, useMemo, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeRaw from "rehype-raw";
import type { Accent, SpeechPlaybackState } from "../types/card";
import { sanitizeStreamingMarkdown } from "../utils/speakMarkdown";
import { SpeakTag } from "./SpeakTag";
import { TierBadge } from "./TierBadge";

interface CardViewerProps {
  /** 累计接收到的流式 Markdown 原文 */
  markdown: string;
  /** 是否仍在流式生成中 */
  isStreaming: boolean;
  /** 正文字号（px） */
  fontSize: number;
  /** 默认口音 */
  defaultAccent: Accent;
  /** 当前正在加载或朗读的英文文本 */
  activeText: string | null;
  /** 当前朗读状态机状态 */
  speechState: SpeechPlaybackState;
  /** 后端统一注册的自定义扩展标签列表 */
  supportedTags?: readonly string[];
  /** 是否允许划选卡片内文本（左侧主屏为 true，右侧延伸子屏为 false） */
  selectable?: boolean;
  /** 点击 `<speak>` 标签时的朗读回调 */
  onSpeak: (text: string, accent: Accent) => void;
}

interface SpeakContextValue {
  defaultAccent: Accent;
  activeText: string | null;
  speechState: SpeechPlaybackState;
  allowSelection: boolean;
  onSpeak: (text: string, accent: Accent) => void;
}

const SpeakContext = createContext<SpeakContextValue>({
  defaultAccent: "us",
  activeText: null,
  speechState: "idle",
  allowSelection: true,
  onSpeak: () => {},
});

/** 稳定的 `<speak>` 包装组件，通过 Context 订阅状态，避免流式重渲染销毁重建按钮 DOM 吞掉点击 */
function SpeakMarkdownNode({
  text,
  accent,
  children,
}: {
  text?: string;
  accent?: string;
  children?: ReactNode;
}) {
  const ctx = useContext(SpeakContext);
  return (
    <SpeakTag
      text={text}
      accent={accent}
      defaultAccent={ctx.defaultAccent}
      activeText={ctx.activeText}
      speechState={ctx.speechState}
      allowSelection={ctx.allowSelection}
      onSpeak={ctx.onSpeak}
    >
      {children}
    </SpeakTag>
  );
}

/** 稳定的 `<tier>` 包装组件，渲染带悬停学习阶段说明的枚举徽章 */
function TierMarkdownNode({
  level,
  children,
}: {
  level?: string;
  children?: ReactNode;
}) {
  return <TierBadge level={level}>{children}</TierBadge>;
}

/** 扩展 react-markdown 组件映射以支持自定义 `<speak>` 与 `<tier>` 标签 */
type ExtendedComponents = Components & {
  speak?: typeof SpeakMarkdownNode;
  tier?: typeof TierMarkdownNode;
};

/** 模块级恒定组件映射表：保证流式分片刷新时 React 复用既有 DOM 节点，首点 100% 生效 */
const MARKDOWN_COMPONENTS: ExtendedComponents = {
  h3: ({ children }) => (
    <h3 className="mb-3 flex flex-wrap items-center gap-2 overflow-visible border-b border-slate-100 pb-2.5 text-[1.15em] font-semibold text-slate-900">
      {children}
    </h3>
  ),
  h4: ({ children }) => (
    <h4 className="mb-2 mt-1 text-[0.98em] font-semibold text-slate-700">
      {children}
    </h4>
  ),
  p: ({ children }) => (
    <p className="my-2.5 leading-relaxed text-slate-700">{children}</p>
  ),
  ul: ({ children }) => (
    <ul className="my-2 space-y-1.5 pl-4 list-disc marker:text-indigo-400 [&_ul]:mt-1.5 [&_ul]:my-0 [&_ul]:space-y-1 [&_ul]:list-[circle] [&_ul]:marker:text-slate-300">
      {children}
    </ul>
  ),
  ol: ({ children }) => (
    <ol className="my-1.5 space-y-1 pl-5 list-decimal marker:font-medium marker:text-slate-400">
      {children}
    </ol>
  ),
  li: ({ children }) => (
    <li className="leading-relaxed text-slate-700">{children}</li>
  ),
  blockquote: ({ children }) => (
    <blockquote className="my-2 border-l-2 border-slate-300 pl-3 text-[0.94em] text-slate-600">
      {children}
    </blockquote>
  ),
  strong: ({ children }) => (
    <strong className="font-semibold text-slate-900">{children}</strong>
  ),
  code: ({ children }) => (
    <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[0.88em] text-indigo-700">
      {children}
    </code>
  ),
  hr: () => <hr className="my-4 border-t border-dashed border-slate-300" />,
  speak: SpeakMarkdownNode,
  tier: TierMarkdownNode,
};

/** 恒定插件列表，避免 react-markdown 每次流式渲染重建解析流水线 */
const REHYPE_PLUGINS = [rehypeRaw];

/**
 * 渲染「Markdown 主体 + 自定义 `<speak>` 标签」的流式学习卡片正文。
 */
export function CardViewer({
  markdown,
  isStreaming,
  fontSize,
  defaultAccent,
  activeText,
  speechState,
  supportedTags = ["speak", "tier"],
  selectable = true,
  onSpeak,
}: CardViewerProps) {
  const safeMarkdown = isStreaming
    ? sanitizeStreamingMarkdown(markdown, supportedTags)
    : markdown;

  const ctxValue = useMemo<SpeakContextValue>(
    () => ({
      defaultAccent,
      activeText,
      speechState,
      allowSelection: selectable,
      onSpeak,
    }),
    [defaultAccent, activeText, speechState, selectable, onSpeak],
  );

  return (
    <SpeakContext.Provider value={ctxValue}>
      <div
        className={[
          "px-5 py-4 text-slate-800",
          selectable ? "select-text" : "select-none",
        ].join(" ")}
        style={{ fontSize: `${fontSize}px` }}
      >
        <ReactMarkdown
          rehypePlugins={REHYPE_PLUGINS}
          components={MARKDOWN_COMPONENTS}
        >
          {safeMarkdown}
        </ReactMarkdown>

        {isStreaming && (
          <span className="mt-2 inline-block h-4 w-1.5 animate-pulse rounded-xs bg-indigo-500 align-middle" />
        )}
      </div>
    </SpeakContext.Provider>
  );
}
