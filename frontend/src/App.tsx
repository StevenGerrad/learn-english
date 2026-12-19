import { useCallback, useEffect, useRef, useState, type PointerEvent } from "react";
import { AuditBanner, AuditProgressBar } from "./components/AuditBanner";
import { CardHeader } from "./components/CardHeader";
import { CardViewer } from "./components/CardViewer";
import {
  SpeechTimeoutClientError,
  fetchBackendConfig,
  speakWithBrowserFallback,
  streamLookupAuditFromApi,
  streamLookupFromApi,
  synthesizeSpeechFromApi,
} from "./services/apiClient";
import type {
  Accent,
  AuditStatusState,
  CardPreferences,
  FloatingToast,
  SpeakPayload,
  SpeechPlaybackState,
} from "./types/card";

/** 朗读等待超时上限（毫秒） */
const SPEECH_TIMEOUT_MS = 3000;

/** 后台核验初始空闲状态 */
const IDLE_AUDIT_STATE: AuditStatusState = {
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

/**
 * 悬浮学习卡片主入口：全铺满无边框卡片布局、支持右下角拖拽缩放、3 秒朗读超时与防重入漂窗提示。
 */
export function App() {
  const [liveQueryText, setLiveQueryText] = useState<string | null>(null);
  const [liveContextSentence, setLiveContextSentence] = useState<string | null>(null);
  const [liveSourceHint, setLiveSourceHint] = useState<string | null>(null);
  const [replayNonce, setReplayNonce] = useState<number>(0);
  const [markdown, setMarkdown] = useState<string>("");
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [activeSpeakText, setActiveSpeakText] = useState<string | null>(null);
  const [speechState, setSpeechState] = useState<SpeechPlaybackState>("idle");
  const [lastPayload, setLastPayload] = useState<SpeakPayload | null>(null);
  const [speechStatus, setSpeechStatus] = useState<string>("");
  const [toast, setToast] = useState<FloatingToast | null>(null);
  const [backendOnline, setBackendOnline] = useState<boolean>(false);
  const [apiKeyConfigured, setApiKeyConfigured] = useState<boolean>(false);
  const [hotkeyLabel, setHotkeyLabel] = useState<string>("Alt+Q");
  const [hotkeyActive, setHotkeyActive] = useState<boolean>(true);
  const [hotkeyError, setHotkeyError] = useState<string | null>(null);
  const [supportedTags, setSupportedTags] = useState<string[]>(["speak", "tier"]);
  const [selectionHint, setSelectionHint] = useState<string | null>(null);
  const [isPinned, setIsPinned] = useState<boolean>(false);
  const [auditState, setAuditState] = useState<AuditStatusState>(IDLE_AUDIT_STATE);
  const [preferences, setPreferences] = useState<CardPreferences>({
    fontSize: 13,
    accent: "us",
  });

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const speechStateRef = useRef<SpeechPlaybackState>("idle");
  const toastTimerRef = useRef<number | null>(null);
  const toastIdRef = useRef<number>(0);
  const groundingEnabledRef = useRef<boolean>(true);
  const hallucinationCountdownRef = useRef<number>(5);

  // 右下角拖拽缩放状态引用
  const resizeDragRef = useRef<{
    pointerId: number;
    startScreenX: number;
    startScreenY: number;
    startWidth: number;
    startHeight: number;
    rafId: number | null;
    pendingW: number;
    pendingH: number;
  } | null>(null);

  const updateSpeechState = useCallback((next: SpeechPlaybackState) => {
    speechStateRef.current = next;
    setSpeechState(next);
  }, []);

  const showToast = useCallback(
    (message: string, variant: FloatingToast["variant"], durationMs: number) => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
      const nextId = ++toastIdRef.current;
      setToast({ id: nextId, message, variant });
      toastTimerRef.current = window.setTimeout(() => {
        setToast((prev) => (prev?.id === nextId ? null : prev));
        toastTimerRef.current = null;
      }, durationMs);
    },
    [],
  );

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  const handleHideWindow = useCallback(() => {
    window.pywebview?.api?.hide_window();
  }, []);

  const handleTogglePin = useCallback(async () => {
    const nextPinned = !isPinned;
    setIsPinned(nextPinned);
    if (window.pywebview?.api?.set_pinned) {
      const resolved = await window.pywebview.api.set_pinned(nextPinned);
      setIsPinned(resolved);
    }
  }, [isPinned]);

  // 初始化拉取后端配置，并检查 URL 查询参数是否携带初始划词文本
  useEffect(() => {
    let mounted = true;
    fetchBackendConfig().then((cfg) => {
      if (!mounted || !cfg) {
        return;
      }
      setBackendOnline(true);
      setApiKeyConfigured(cfg.api_key_configured);
      setHotkeyLabel(cfg.hotkey);
      setHotkeyActive(cfg.hotkey_active);
      setHotkeyError(cfg.hotkey_error);
      if (cfg.supported_tags?.length) {
        setSupportedTags(cfg.supported_tags);
      }
      groundingEnabledRef.current = cfg.grounding_enabled ?? true;
      hallucinationCountdownRef.current = Math.max(
        1,
        cfg.hallucination_countdown_seconds ?? 5,
      );
      setPreferences((prev) => ({
        ...prev,
        fontSize: cfg.font_size,
        accent: cfg.default_accent,
      }));
    });

    const params = new URLSearchParams(window.location.search);
    const initialText = params.get("text")?.trim();
    if (initialText) {
      setLiveQueryText(initialText);
    }

    return () => {
      mounted = false;
    };
  }, []);

  // 按 Esc 键快速隐藏，或点击弹窗外部（窗口失焦且未处于拖拽缩放中）时自动隐藏至系统托盘
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        handleHideWindow();
      }
    };
    const onWindowBlur = () => {
      if (resizeDragRef.current !== null) {
        return;
      }
      window.pywebview?.api?.on_window_blur();
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("blur", onWindowBlur);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("blur", onWindowBlur);
    };
  }, [handleHideWindow]);

  // 监听 Windows 桌面壳通过全局热键派发的自定义划词事件与空选区聚焦事件
  useEffect(() => {
    const onDesktopLookup = (event: Event) => {
      const custom = event as CustomEvent<{
        text?: string;
        contextSentence?: string | null;
        sourceHint?: string | null;
      }>;
      const text = custom.detail?.text?.trim();
      if (!text) {
        return;
      }
      setSelectionHint(null);
      setLiveQueryText(text);
      setLiveContextSentence(custom.detail?.contextSentence?.trim() || null);
      setLiveSourceHint(custom.detail?.sourceHint?.trim() || null);
      setReplayNonce((n) => n + 1);
    };

    const onFocusInput = () => {
      setSelectionHint("当前窗口未检测到选中文字，请直接在此输入单词/句子解析");
    };

    window.addEventListener("learn-english:lookup", onDesktopLookup);
    window.addEventListener("learn-english:focus-input", onFocusInput);
    return () => {
      window.removeEventListener("learn-english:lookup", onDesktopLookup);
      window.removeEventListener("learn-english:focus-input", onFocusInput);
    };
  }, []);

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

  // 幻觉判定后的 5 秒强制自动替换倒计时（不提供取消，点击立即替换按钮可提前完成）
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

  // 仅在存在真实划词/输入文本时请求后端 SSE 流式解析，首轮完成后在后台启动防幻觉核验
  useEffect(() => {
    if (!liveQueryText) {
      setMarkdown("");
      setIsStreaming(false);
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
          liveQueryText,
          preferences.accent,
          controller.signal,
          {
            contextSentence: liveContextSentence,
            sourceHint: liveSourceHint,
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

      // 第二阶段：后台隐式检索离线/在线权威词典并执行幻觉核验与内容补充审查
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
            text: liveQueryText,
            draftMarkdown: fullDraft,
            accent: preferences.accent,
            contextSentence: liveContextSentence,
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
            showToast(`${ev.sourceName} 异常：${ev.message}`, "error", 3200);
          } else if (ev.type === "error") {
            console.warn("[learn-english] Audit error:", ev.message);
            showToast(ev.message, "error", 3200);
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
        showToast(msg, "error", 3200);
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
    liveQueryText,
    liveContextSentence,
    liveSourceHint,
    preferences.accent,
    replayNonce,
    showToast,
  ]);

  const stopCurrentAudio = useCallback(() => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = null;
    }
  }, []);

  useEffect(() => stopCurrentAudio, [stopCurrentAudio]);

  const finishPlayback = useCallback(() => {
    stopCurrentAudio();
    updateSpeechState("idle");
    setActiveSpeakText(null);
  }, [stopCurrentAudio, updateSpeechState]);

  const handleSpeak = useCallback(
    async (text: string, accent: Accent) => {
      // 朗读尚未结束或正在等待合成期间，忽略新的点击并弹出轻巧小漂窗提示
      if (speechStateRef.current === "playing") {
        showToast("正在朗读中，请等待读完", "mini", 1600);
        return;
      }
      if (speechStateRef.current === "loading") {
        showToast("读音准备中，请稍候", "mini", 1600);
        return;
      }

      updateSpeechState("loading");
      setActiveSpeakText(text);
      setLastPayload({ text, accent });
      stopCurrentAudio();

      if (backendOnline) {
        try {
          const audio = await synthesizeSpeechFromApi(
            text,
            accent,
            SPEECH_TIMEOUT_MS,
          );
          const url = URL.createObjectURL(audio.blob);
          audioUrlRef.current = url;
          const player = new Audio(url);
          audioRef.current = player;
          setSpeechStatus(
            `${audio.engine} (${accent.toUpperCase()}) · ${
              audio.cacheHit ? "cache: hit" : "cache: miss"
            }`,
          );
          updateSpeechState("playing");
          player.onended = finishPlayback;
          player.onerror = finishPlayback;
          await player.play();
          return;
        } catch (err) {
          finishPlayback();
          if (err instanceof SpeechTimeoutClientError) {
            console.warn("[learn-english] TTS timeout:", text, err.message);
            setSpeechStatus("读音生成超时（>3s）");
            showToast(err.message, "warning", 2000);
            return;
          }
          const msg = err instanceof Error ? err.message : "语音合成失败";
          console.warn("[learn-english] TTS error:", text, msg);
          setSpeechStatus(msg);
          showToast(msg, "warning", 2000);
          return;
        }
      }

      // 仅在纯离线无后端预览时使用浏览器兜底
      updateSpeechState("playing");
      speakWithBrowserFallback(text, accent, finishPlayback);
    },
    [backendOnline, finishPlayback, showToast, stopCurrentAudio, updateSpeechState],
  );

  const handleLookupText = (text: string) => {
    setSelectionHint(null);
    setLiveQueryText(text);
    setLiveContextSentence(null);
    setLiveSourceHint(null);
    setReplayNonce((n) => n + 1);
  };

  // 右下角拖拽调节悬浮窗宽度与高度
  const handleResizePointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (!window.pywebview?.api?.resize_window) {
      return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    resizeDragRef.current = {
      pointerId: event.pointerId,
      startScreenX: event.screenX,
      startScreenY: event.screenY,
      startWidth: window.innerWidth,
      startHeight: window.innerHeight,
      rafId: null,
      pendingW: window.innerWidth,
      pendingH: window.innerHeight,
    };
  };

  const handleResizePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const drag = resizeDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    drag.pendingW = Math.max(380, Math.min(1400, drag.startWidth + (event.screenX - drag.startScreenX)));
    drag.pendingH = Math.max(360, Math.min(1200, drag.startHeight + (event.screenY - drag.startScreenY)));
    if (drag.rafId === null) {
      drag.rafId = window.requestAnimationFrame(() => {
        const current = resizeDragRef.current;
        if (!current) {
          return;
        }
        current.rafId = null;
        window.pywebview?.api?.resize_window(current.pendingW, current.pendingH);
      });
    }
  };

  const handleResizePointerUp = (event: PointerEvent<HTMLDivElement>) => {
    const drag = resizeDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    if (drag.rafId !== null) {
      window.cancelAnimationFrame(drag.rafId);
    }
    window.pywebview?.api?.resize_window(drag.pendingW, drag.pendingH);
    resizeDragRef.current = null;
  };

  return (
    <div className="relative flex h-screen w-screen flex-col overflow-hidden border border-slate-200 bg-white">
      <CardHeader
        onLookupText={handleLookupText}
        onReplay={() => liveQueryText && setReplayNonce((n) => n + 1)}
        canReplay={Boolean(liveQueryText)}
        backendOnline={backendOnline}
        apiKeyConfigured={apiKeyConfigured}
        hotkeyLabel={hotkeyLabel}
        hotkeyActive={hotkeyActive}
        isPinned={isPinned}
        onTogglePin={handleTogglePin}
        onHideWindow={handleHideWindow}
        preferences={preferences}
        onChangePreferences={setPreferences}
      />

      {backendOnline && !apiKeyConfigured && (
        <div className="shrink-0 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-800">
          请在项目根目录 <code className="font-mono">.env</code> 中填入{" "}
          <code className="font-mono">DEEPSEEK_API_KEY</code> 后重新双击 launch.vbs。
        </div>
      )}

      {backendOnline && !hotkeyActive && (
        <div className="shrink-0 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-800">
          <strong>全局热键未生效：</strong>
          {hotkeyError || `热键 ${hotkeyLabel.toUpperCase()} 已被其他软件占用。`}
          <span className="ml-1">释放占用后，重新双击 launch.vbs 即可自动重启并重新注册。</span>
        </div>
      )}

      {selectionHint && (
        <div className="flex shrink-0 items-center justify-between border-b border-slate-200 bg-slate-50 px-4 py-1.5 text-xs text-slate-600">
          <span>{selectionHint}</span>
          <button
            type="button"
            onClick={() => setSelectionHint(null)}
            className="cursor-pointer rounded px-1 text-slate-400 hover:text-slate-700"
          >
            ×
          </button>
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
            fontSize={preferences.fontSize}
            defaultAccent={preferences.accent}
            activeText={activeSpeakText}
            speechState={speechState}
            supportedTags={supportedTags}
            onSpeak={handleSpeak}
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

      {/* 卡片内短暂漂窗提示（超时警示 / 外部词典报错自动消失 / 防重入轻提示） */}
      {toast && (
        <div className="pointer-events-none fixed bottom-12 left-1/2 z-30 max-w-[90%] -translate-x-1/2">
          <div
            className={
              toast.variant === "error"
                ? "rounded-lg border border-rose-300 bg-rose-50/95 px-3.5 py-1.5 text-xs font-medium text-rose-900 shadow-md"
                : toast.variant === "warning"
                  ? "rounded-lg border border-amber-300 bg-amber-50/95 px-3.5 py-1.5 text-xs font-medium text-amber-900 shadow-md"
                  : "rounded-full bg-slate-900/85 px-2.5 py-1 text-[11px] text-white shadow-sm"
            }
          >
            {toast.message}
          </div>
        </div>
      )}

      {/* 幻觉 5 秒倒计时强制替换条 / 可选权威内容补充条 */}
      <AuditBanner audit={auditState} onApplyRevision={applyAuditRevision} />

      <footer className="relative flex shrink-0 items-center justify-between border-t border-slate-100 bg-slate-50/80 px-4 py-2 pr-7 text-[11px] text-slate-500">
        {/* 底栏顶缘防幻觉核验细进度条 */}
        <AuditProgressBar audit={auditState} />

        <span className="flex min-w-0 items-center gap-1.5 truncate">
          {liveQueryText ? (
            <>
              <span className="truncate">
                划词：<strong className="text-slate-700">{liveQueryText}</strong>
              </span>
              {liveContextSentence && (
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
        <span className="ml-3 shrink-0 font-mono">
          {speechStatus ||
            (lastPayload
              ? `TTS(${lastPayload.accent}): "${lastPayload.text.slice(0, 24)}${
                  lastPayload.text.length > 24 ? "..." : ""
                }"`
              : "点击卡片内 🔊 英文片段即可朗读")}
        </span>

        {/* 右下角拖拽缩放手柄 */}
        <div
          onPointerDown={handleResizePointerDown}
          onPointerMove={handleResizePointerMove}
          onPointerUp={handleResizePointerUp}
          onPointerCancel={handleResizePointerUp}
          title="按住拖动以调整悬浮窗宽高度"
          className="absolute right-0 bottom-0 flex h-5 w-5 cursor-nwse-resize select-none items-end justify-end p-1 text-slate-400 hover:text-indigo-600"
        >
          <svg
            width="10"
            height="10"
            viewBox="0 0 10 10"
            fill="none"
            className="pointer-events-none"
          >
            <path
              d="M9 1L1 9M9 5L5 9"
              stroke="currentColor"
              strokeWidth="1.4"
              strokeLinecap="round"
            />
          </svg>
        </div>
      </footer>
    </div>
  );
}

export default App;
