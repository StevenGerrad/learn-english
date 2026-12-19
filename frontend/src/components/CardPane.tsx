import { X } from "lucide-react";
import type { LookupCardSession } from "../hooks/useLookupCardSession";
import type {
  Accent,
  LookupQueryPayload,
  SpeakPayload,
  SpeechPlaybackState,
} from "../types/card";
import { AuditBanner, AuditProgressBar } from "./AuditBanner";
import { CardViewer } from "./CardViewer";

interface CardPaneProps {
  /** 面板角色：主屏（允许划选延伸）或右侧延伸子屏（禁止划选阻断二次递归） */
  paneRole: "primary" | "secondary";
  /** 是否允许划选面板内文本 */
  selectable: boolean;
  /** 当前面板查词载荷 */
  query: LookupQueryPayload | null;
  /** 当前面板的完整查词+核验会话状态 */
  session: LookupCardSession;
  /** 卡片正文字号（px） */
  fontSize: number;
  /** 默认口音 */
  defaultAccent: Accent;
  /** 全局当前正在朗读或加载的英文文本 */
  activeSpeakText: string | null;
  /** 全局语音播放状态机 */
  speechState: SpeechPlaybackState;
  /** 后端统一注册的自定义标签列表 */
  supportedTags: readonly string[];
  /** 全局热键标签（主屏空态引导用） */
  hotkeyLabel: string;
  /** 全局语音引擎状态文本（主屏底栏右侧展示） */
  speechStatus?: string;
  /** 最近一次朗读载荷（主屏底栏右侧展示） */
  lastPayload?: SpeakPayload | null;
  /** 面板容器附加样式 */
  className?: string;
  /** 点击 `<speak>` 标签时的朗读回调 */
  onSpeak: (text: string, accent: Accent) => void;
  /** 仅关闭右侧延伸子屏的回调（仅 secondary 面板传入） */
  onCloseSecondary?: () => void;
}

/**
 * 可复用的单张学习卡片面板组件（主屏与右侧延伸子屏共用同一套渲染、核验进度与底栏结构）。
 */
export function CardPane({
  paneRole,
  selectable,
  query,
  session,
  fontSize,
  defaultAccent,
  activeSpeakText,
  speechState,
  supportedTags,
  hotkeyLabel,
  speechStatus,
  lastPayload,
  className = "",
  onSpeak,
  onCloseSecondary,
}: CardPaneProps) {
  const { markdown, isStreaming, errorMessage, auditState, applyAuditRevision } =
    session;

  return (
    <section
      data-pane={paneRole}
      className={[
        "flex min-h-0 min-w-0 flex-col overflow-hidden",
        selectable ? "" : "select-none",
        className,
      ].join(" ")}
    >
      {/* 右侧延伸子屏专属顶部条：展示延伸查阅词与独立关闭按钮（仅关闭子屏，保留主屏） */}
      {paneRole === "secondary" && (
        <div className="flex shrink-0 items-center justify-between border-b border-slate-200/80 bg-slate-100/75 px-4 py-1.5 text-xs">
          <div className="flex min-w-0 items-center gap-2">
            <span className="shrink-0 rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
              延伸查阅
            </span>
            <span className="truncate font-medium text-slate-800" title={query?.text}>
              {query?.text}
            </span>
          </div>
          {onCloseSecondary && (
            <button
              type="button"
              onClick={onCloseSecondary}
              title="关闭右侧延伸子屏 (Esc)"
              className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-slate-500 transition-colors hover:bg-slate-200/80 hover:text-slate-900"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}

      {errorMessage && (
        <div className="shrink-0 border-b border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-700">
          {errorMessage}
        </div>
      )}

      <div className="flex-1 overflow-y-auto">
        {markdown || isStreaming ? (
          <CardViewer
            markdown={markdown}
            isStreaming={isStreaming}
            fontSize={fontSize}
            defaultAccent={defaultAccent}
            activeText={activeSpeakText}
            speechState={speechState}
            supportedTags={supportedTags}
            selectable={selectable}
            onSpeak={onSpeak}
          />
        ) : (
          <div className="flex h-full flex-col items-center justify-center px-6 py-10 text-center text-xs leading-relaxed text-slate-500">
            <p className="text-sm font-medium text-slate-700">
              等待划词或输入英文内容
            </p>
            <p className="mt-1.5">
              在 PDF、网页或任意编辑器中选中英文后按{" "}
              <kbd className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">
                {hotkeyLabel.toUpperCase()}
              </kbd>
              ，或直接在上方输入框输入单词 / 句子开始学习。
            </p>
          </div>
        )}
      </div>

      {/* 幻觉 5 秒倒计时强制替换条 / 按需权威内容补充条 */}
      <AuditBanner audit={auditState} onApplyRevision={applyAuditRevision} />

      <footer className="relative flex shrink-0 items-center justify-between border-t border-slate-100 bg-slate-50/80 px-4 py-2 pr-7 text-[11px] text-slate-500">
        {/* 底栏顶缘防幻觉核验细进度条 */}
        <AuditProgressBar audit={auditState} />

        <span className="flex min-w-0 items-center gap-1.5 truncate">
          {query ? (
            <>
              <span className="truncate">
                {paneRole === "secondary" ? "延伸：" : "划词："}
                <strong className="text-slate-700">{query.text}</strong>
              </span>
              {query.contextSentence && (
                <span className="shrink-0 rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                  含语境
                </span>
              )}
              {auditState.phase !== "idle" && auditState.label && (
                <span
                  title={auditState.summary || auditState.label}
                  className={[
                    "truncate rounded px-1.5 py-0.5 text-[10px] font-medium",
                    auditState.phase === "verified" || auditState.phase === "applied"
                      ? "bg-emerald-50 text-emerald-700"
                      : auditState.phase === "hallucination" || auditState.phase === "error"
                        ? "bg-rose-50 text-rose-700"
                        : auditState.phase === "enrichable"
                          ? "bg-indigo-50 text-indigo-700"
                          : "bg-slate-200/70 text-slate-600",
                  ].join(" ")}
                >
                  {auditState.label}
                </span>
              )}
            </>
          ) : (
            "按住顶部标题栏可拖动卡片"
          )}
        </span>

        {paneRole === "primary" ? (
          <span className="ml-3 shrink-0 font-mono">
            {speechStatus ||
              (lastPayload
                ? `TTS(${lastPayload.accent}): "${lastPayload.text.slice(0, 20)}${
                    lastPayload.text.length > 20 ? "..." : ""
                  }"`
                : `选中释义生词按 ${hotkeyLabel.toUpperCase()} 可右侧延伸查阅`)}
          </span>
        ) : (
          <span className="ml-3 shrink-0 text-[10px] text-slate-400">
            子屏只读 · 按 Esc 收起
          </span>
        )}
      </footer>
    </section>
  );
}
