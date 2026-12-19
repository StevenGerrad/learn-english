import { useCallback, useEffect, useState, type MutableRefObject } from "react";
import {
  streamLookupAuditFromApi,
  streamLookupFromApi,
} from "../services/apiClient";
import type {
  Accent,
  AuditStatusState,
  FloatingToast,
  LookupQueryPayload,
} from "../types/card";

/** 后台核验初始空闲状态 */
export const IDLE_AUDIT_STATE: AuditStatusState = {
  phase: "idle",
  percent: 0,
  label: "",
  summary: "",
  issues: [],
  enrichments: [],
  revisedMarkdown: "",
  sourcesUsed: [],
  countdownSeconds: null,
};

export interface LookupCardSession {
  /** 当前展示的卡片 Markdown 正文 */
  markdown: string;
  /** 首轮流式生成是否进行中 */
  isStreaming: boolean;
  /** 首轮查词错误提示 */
  errorMessage: string | null;
  /** 第二阶段后台防幻觉核验与内容补充状态 */
  auditState: AuditStatusState;
  /** 立即应用修订版（幻觉修正或用户主动点击补充） */
  applyAuditRevision: (kind: "hallucination" | "enrichable") => void;
}

interface UseLookupCardSessionOptions {
  /** 当前面板要查询的词句载荷；为 null 时保持空闲 */
  query: LookupQueryPayload | null;
  /** 默认朗读口音 */
  accent: Accent;
  /** 是否开启后台防幻觉核验的稳定引用 */
  groundingEnabledRef: MutableRefObject<boolean>;
  /** 幻觉强制替换倒计时秒数的稳定引用 */
  hallucinationCountdownRef: MutableRefObject<number>;
  /** 触发全局短时漂窗提示的回调 */
  onShowToast: (
    message: string,
    variant: FloatingToast["variant"],
    durationMs: number,
  ) => void;
}

/**
 * 通用学习卡片会话 Hook（主屏与右侧延伸子屏完全复用同一套核心逻辑）：
 * 负责 Phase 1 流式查词 → Phase 2 后台权威核验 SSE → 5 秒幻觉自动替换倒计时 → 切词中止旧请求。
 */
export function useLookupCardSession({
  query,
  accent,
  groundingEnabledRef,
  hallucinationCountdownRef,
  onShowToast,
}: UseLookupCardSessionOptions): LookupCardSession {
  const [markdown, setMarkdown] = useState<string>("");
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [auditState, setAuditState] = useState<AuditStatusState>(IDLE_AUDIT_STATE);

  const applyAuditRevision = useCallback((kind: "hallucination" | "enrichable") => {
    setAuditState((prev) => {
      if (!prev.revisedMarkdown.trim()) {
        return prev;
      }
      setMarkdown(prev.revisedMarkdown);
      return {
        ...prev,
        phase: "applied",
        percent: 100,
        countdownSeconds: null,
        appliedKind: kind,
        label:
          kind === "hallucination"
            ? "已替换为权威核验版"
            : "已补充权威词典内容",
      };
    });
  }, []);

  // 幻觉判定后的 5 秒强制自动替换倒计时（不提供取消按钮；点击立即替换可提前触发）
  useEffect(() => {
    if (auditState.phase !== "hallucination" || auditState.countdownSeconds === null) {
      return;
    }
    if (auditState.countdownSeconds <= 0) {
      applyAuditRevision("hallucination");
      return;
    }
    const timer = window.setTimeout(() => {
      setAuditState((prev) =>
        prev.phase === "hallucination" && prev.countdownSeconds !== null
          ? { ...prev, countdownSeconds: prev.countdownSeconds - 1 }
          : prev,
      );
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [auditState.phase, auditState.countdownSeconds, applyAuditRevision]);

  // 驱动 Phase 1 流式生成与 Phase 2 后台防幻觉核验
  useEffect(() => {
    if (!query || !query.text.trim()) {
      setMarkdown("");
      setIsStreaming(false);
      setErrorMessage(null);
      setAuditState(IDLE_AUDIT_STATE);
      return;
    }

    const controller = new AbortController();
    setMarkdown("");
    setErrorMessage(null);
    setIsStreaming(true);
    setAuditState(IDLE_AUDIT_STATE);

    (async () => {
      let fullDraft = "";
      try {
        for await (const chunk of streamLookupFromApi(
          query.text,
          accent,
          controller.signal,
          {
            contextSentence: query.contextSentence,
            sourceHint: query.sourceHint,
          },
        )) {
          if (controller.signal.aborted) {
            return;
          }
          if (chunk.delta) {
            fullDraft += chunk.delta;
            setMarkdown((prev) => prev + chunk.delta);
          }
        }
      } catch (err) {
        if (controller.signal.aborted) {
          return;
        }
        const message = err instanceof Error ? err.message : "流式加载失败";
        setErrorMessage(message);
        setIsStreaming(false);
        return;
      }

      if (controller.signal.aborted) {
        return;
      }
      setIsStreaming(false);

      if (!fullDraft.trim() || !groundingEnabledRef.current) {
        return;
      }

      setAuditState({
        ...IDLE_AUDIT_STATE,
        phase: "running",
        percent: 12,
        label: "正在准备权威词典核验...",
      });

      try {
        for await (const ev of streamLookupAuditFromApi(
          {
            text: query.text,
            draftMarkdown: fullDraft,
            accent,
            contextSentence: query.contextSentence,
          },
          controller.signal,
        )) {
          if (controller.signal.aborted) {
            return;
          }
          if (ev.type === "progress") {
            setAuditState((prev) => ({
              ...prev,
              phase: "running",
              percent: ev.percent,
              label: ev.label,
              sourcesUsed: ev.sourcesUsed ?? prev.sourcesUsed,
            }));
          } else if (ev.type === "warning") {
            console.warn(
              "[learn-english] Grounding source warning:",
              ev.sourceName,
              ev.message,
            );
            onShowToast(`${ev.sourceName} 异常：${ev.message}`, "error", 3200);
          } else if (ev.type === "error") {
            console.warn("[learn-english] Audit error:", ev.message);
            onShowToast(ev.message, "error", 3200);
            setAuditState((prev) => ({
              ...prev,
              phase: "error",
              percent: 100,
              label: "权威核验异常",
              summary: ev.message,
            }));
          } else if (ev.type === "result") {
            if (ev.verdict === "hallucination" && ev.revisedMarkdown.trim()) {
              setAuditState({
                phase: "hallucination",
                percent: 100,
                label: "发现偏差 · 即将自动替换",
                summary: ev.summary,
                issues: ev.issues,
                enrichments: [],
                revisedMarkdown: ev.revisedMarkdown,
                sourcesUsed: ev.sourcesUsed,
                countdownSeconds: hallucinationCountdownRef.current,
              });
            } else if (ev.verdict === "enrichable" && ev.revisedMarkdown.trim()) {
              setAuditState({
                phase: "enrichable",
                percent: 100,
                label: "发现可补充权威内容",
                summary: ev.summary,
                issues: [],
                enrichments: ev.enrichments,
                revisedMarkdown: ev.revisedMarkdown,
                sourcesUsed: ev.sourcesUsed,
                countdownSeconds: null,
              });
            } else if (ev.verdict === "skipped") {
              setAuditState({
                ...IDLE_AUDIT_STATE,
                phase: "skipped",
                percent: 100,
                label: ev.summary,
                summary: ev.summary,
              });
            } else {
              const sourceTag =
                ev.sourcesUsed.length > 0 ? `（${ev.sourcesUsed.join(" / ")}）` : "";
              setAuditState({
                ...IDLE_AUDIT_STATE,
                phase: "verified",
                percent: 100,
                label: `已核验通过${sourceTag}`,
                summary: ev.summary,
                sourcesUsed: ev.sourcesUsed,
              });
            }
          }
        }
      } catch (err) {
        if (controller.signal.aborted) {
          return;
        }
        const msg = err instanceof Error ? err.message : "后台防幻觉核验异常";
        console.warn("[learn-english] Audit stream exception:", msg);
        onShowToast(msg, "error", 3200);
        setAuditState((prev) => ({
          ...prev,
          phase: "error",
          percent: 100,
          label: "权威核验异常",
          summary: msg,
        }));
      }
    })();

    return () => {
      controller.abort();
    };
  }, [
    query?.text,
    query?.contextSentence,
    query?.sourceHint,
    query?.nonce,
    accent,
    groundingEnabledRef,
    hallucinationCountdownRef,
    onShowToast,
  ]);

  return {
    markdown,
    isStreaming,
    errorMessage,
    auditState,
    applyAuditRevision,
  };
}
