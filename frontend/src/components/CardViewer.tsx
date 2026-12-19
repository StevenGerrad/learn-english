import ReactMarkdown, { type Components } from "react-markdown";
import rehypeRaw from "rehype-raw";
import type { Accent } from "../types/card";
import { sanitizeStreamingMarkdown } from "../utils/speakMarkdown";
import { SpeakTag } from "./SpeakTag";

interface CardViewerProps {
  /** 累计接收到的流式 Markdown 原文 */
  markdown: string;
  /** 是否仍在流式生成中 */
  isStreaming: boolean;
  /** 正文字号（px） */
  fontSize: number;
  /** 默认口音 */
  defaultAccent: Accent;
  /** 当前正在朗读的英文文本 */
  activeText: string | null;
  /** 点击 `<speak>` 标签时的朗读回调 */
  onSpeak: (text: string, accent: Accent) => void;
}

/** 扩展 react-markdown 组件映射以支持自定义 `<speak>` 标签 */
type ExtendedComponents = Components & {
  speak?: (props: {
    text?: string;
    accent?: string;
    children?: React.ReactNode;
  }) => React.ReactNode;
};

/**
 * 渲染「Markdown 主体 + 自定义 `<speak>` 标签」的流式学习卡片正文。
 */
export function CardViewer({
  markdown,
  isStreaming,
  fontSize,
  defaultAccent,
  activeText,
  onSpeak,
}: CardViewerProps) {
  const safeMarkdown = isStreaming
    ? sanitizeStreamingMarkdown(markdown)
    : markdown;

  const components: ExtendedComponents = {
    h3: ({ children }) => (
      <h3 className="mb-3 flex flex-wrap items-center gap-2 border-b border-slate-100 pb-2.5 text-[1.15em] font-semibold text-slate-900">
        {children}
      </h3>
    ),
    p: ({ children }) => (
      <p className="my-2.5 leading-relaxed text-slate-700">{children}</p>
    ),
    ul: ({ children }) => (
      <ul className="my-2.5 space-y-2 pl-4 list-disc marker:text-indigo-400">
        {children}
      </ul>
    ),
    li: ({ children }) => (
      <li className="leading-relaxed text-slate-700">{children}</li>
    ),
    strong: ({ children }) => (
      <strong className="font-semibold text-slate-900">{children}</strong>
    ),
    code: ({ children }) => (
      <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[0.88em] text-indigo-700">
        {children}
      </code>
    ),
    hr: () => <hr className="my-3 border-slate-100" />,
    speak: ({ text, accent, children }) => (
      <SpeakTag
        text={text}
        accent={accent}
        defaultAccent={defaultAccent}
        activeText={activeText}
        onSpeak={onSpeak}
      >
        {children}
      </SpeakTag>
    ),
  };

  return (
    <div
      className="px-5 py-4 text-slate-800"
      style={{ fontSize: `${fontSize}px` }}
    >
      <ReactMarkdown rehypePlugins={[rehypeRaw]} components={components}>
        {safeMarkdown}
      </ReactMarkdown>

      {isStreaming && (
        <span className="mt-2 inline-block h-4 w-1.5 animate-pulse rounded-xs bg-indigo-500 align-middle" />
      )}
    </div>
  );
}
