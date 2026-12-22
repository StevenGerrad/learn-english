import { useCallback, useEffect, useRef, useState, type PointerEvent } from "react";
import { CardHeader } from "./components/CardHeader";
import { CardPane } from "./components/CardPane";
import { useLookupCardSession } from "./hooks/useLookupCardSession";
import {
  SpeechTimeoutClientError,
  fetchBackendConfig,
  speakWithBrowserFallback,
  synthesizeSpeechFromApi,
} from "./services/apiClient";
import type {
  Accent,
  CardPreferences,
  FloatingToast,
  LookupQueryPayload,
  SpeakPayload,
  SpeechPlaybackState,
} from "./types/card";
import { readPrimaryPaneSelection } from "./utils/domSelection";

/** 朗读等待超时上限（毫秒） */
const SPEECH_TIMEOUT_MS = 3000;

/**
 * 悬浮学习卡片主入口：
 * - 单屏/向右扩一倍双屏延伸查阅（深度严格为 1，右侧子屏禁选阻断二次递归）；
 * - 主屏与子屏完全复用同一套流式查词 + 后台防幻觉核验核心会话逻辑；
 * - 独立子屏关闭按钮、主屏连带关闭按钮、分级 Esc 收起与点击双屏外部整体收起。
 */
export function App() {
  const [primaryQuery, setPrimaryQuery] = useState<LookupQueryPayload | null>(null);
  const [secondaryQuery, setSecondaryQuery] = useState<LookupQueryPayload | null>(null);
  const [activeSpeakText, setActiveSpeakText] = useState<string | null>(null);
  const [speechState, setSpeechState] = useState<SpeechPlaybackState>("idle");
  const [lastPayload, setLastPayload] = useState<SpeakPayload | null>(null);
  const [speechStatus, setSpeechStatus] = useState<string>("");
  const [toast, setToast] = useState<FloatingToast | null>(null);
  const isMacInitial =
    typeof navigator !== "undefined" &&
    /mac/i.test(navigator.userAgent || navigator.platform || "");
  const [backendOnline, setBackendOnline] = useState<boolean>(false);
  const [apiKeyConfigured, setApiKeyConfigured] = useState<boolean>(false);
  const [platformName, setPlatformName] = useState<string>(
    isMacInitial ? "macos" : "windows",
  );
  const [accessibilityTrusted, setAccessibilityTrusted] = useState<boolean>(true);
  const [externalSelectionRead, setExternalSelectionRead] = useState(false);
  const [hotkeyLabel, setHotkeyLabel] = useState<string>(
    isMacInitial ? "Option + Q" : "Alt + Q",
  );
  const [hotkeyActive, setHotkeyActive] = useState<boolean>(true);
  const [hotkeyError, setHotkeyError] = useState<string | null>(null);
  const [supportedTags, setSupportedTags] = useState<string[]>(["speak", "tier"]);
  const [selectionHint, setSelectionHint] = useState<string | null>(null);
  const [isPinned, setIsPinned] = useState<boolean>(false);
  const [preferences, setPreferences] = useState<CardPreferences>({
    fontSize: 13,
    accent: "us",
  });

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const speechStateRef = useRef<SpeechPlaybackState>("idle");
  const toastTimerRef = useRef<number | null>(null);
  const toastIdRef = useRef<number>(0);
  const nonceRef = useRef<number>(0);
  const groundingEnabledRef = useRef<boolean>(true);
  const hallucinationCountdownRef = useRef<number>(5);
  const hasSecondaryRef = useRef<boolean>(false);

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

  hasSecondaryRef.current = secondaryQuery !== null;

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

  // 主屏与右侧延伸子屏共享同一套核心查词+防幻觉核验 Hook
  const primarySession = useLookupCardSession({
    query: primaryQuery,
    accent: preferences.accent,
    groundingEnabledRef,
    hallucinationCountdownRef,
    onShowToast: showToast,
  });

  const secondarySession = useLookupCardSession({
    query: secondaryQuery,
    accent: preferences.accent,
    groundingEnabledRef,
    hallucinationCountdownRef,
    onShowToast: showToast,
  });

  // 仅关闭右侧延伸子屏并收回窗口至单屏宽度，保留左侧主屏内容
  const handleCloseSecondary = useCallback(() => {
    setSecondaryQuery(null);
    window.pywebview?.api?.set_expanded_mode?.(false);
  }, []);

  // 关闭主屏（连带收起右侧延伸子屏并隐藏整个悬浮窗）
  const handleHideWindow = useCallback(() => {
    setSecondaryQuery(null);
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
      setHotkeyLabel(cfg.hotkey_label || cfg.hotkey);
      if (cfg.platform) {
        setPlatformName(cfg.platform);
      }
      setAccessibilityTrusted(cfg.accessibility_trusted ?? true);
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
      setPrimaryQuery({
        text: initialText,
        contextSentence: null,
        sourceHint: null,
        nonce: ++nonceRef.current,
      });
    }

    return () => {
      mounted = false;
    };
  }, []);

  // 分级 Esc（双屏时先关右侧子屏，单屏时隐藏整个悬浮窗）与点击外部自动整体隐藏
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") {
        return;
      }
      if (hasSecondaryRef.current) {
        handleCloseSecondary();
      } else {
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
  }, [handleCloseSecondary, handleHideWindow]);

  // 监听桌面壳派发的外部划词、应用内延伸查词、空选区聚焦与整体收起事件
  useEffect(() => {
    const applyLookupPayload = (detail?: {
      text?: string;
      contextSentence?: string | null;
      sourceHint?: string | null;
    } | null) => {
      const text = detail?.text?.trim();
      if (!text) {
        return;
      }
      window.__LEARN_ENGLISH_PENDING_LOOKUP__ = null;
      setExternalSelectionRead(true);
      setSelectionHint(null);
      setSecondaryQuery(null);
      setPrimaryQuery({
        text,
        contextSentence: detail?.contextSentence?.trim() || null,
        sourceHint: detail?.sourceHint?.trim() || null,
        nonce: ++nonceRef.current,
      });
    };

    const onDesktopLookup = (event: Event) => {
      const custom = event as CustomEvent<{
        text?: string;
        contextSentence?: string | null;
        sourceHint?: string | null;
      }>;
      applyLookupPayload(custom.detail);
    };

    const onNestedHotkey = () => {
      const extracted = readPrimaryPaneSelection();
      if (!extracted) {
        showToast("请在左侧主卡片中选中英文再按热键延伸查阅", "mini", 1800);
        return;
      }
      window.pywebview?.api?.set_expanded_mode?.(true);
      setSecondaryQuery({
        text: extracted.text,
        contextSentence: extracted.contextSentence,
        sourceHint: "learn-english 主卡片",
        nonce: ++nonceRef.current,
      });
    };

    const onCollapseSecondary = () => {
      setSecondaryQuery(null);
    };

    const onFocusInput = () => {
      window.__LEARN_ENGLISH_PENDING_FOCUS__ = false;
      setExternalSelectionRead(false);
      fetchBackendConfig().then((cfg) => {
        if (cfg) {
          setAccessibilityTrusted(cfg.accessibility_trusted ?? true);
        }
      });
      setSelectionHint("当前窗口未检测到选中文字，请直接在此输入单词/句子解析");
    };

    window.addEventListener("learn-english:lookup", onDesktopLookup);
    window.addEventListener("learn-english:nested-hotkey", onNestedHotkey);
    window.addEventListener("learn-english:collapse-secondary", onCollapseSecondary);
    window.addEventListener("learn-english:focus-input", onFocusInput);

    // 消费隐藏态 WebView 冷启动阶段可能早于监听挂载到达的首帧事件
    if (window.__LEARN_ENGLISH_PENDING_LOOKUP__) {
      applyLookupPayload(window.__LEARN_ENGLISH_PENDING_LOOKUP__);
    } else if (window.__LEARN_ENGLISH_PENDING_FOCUS__) {
      onFocusInput();
    }

    return () => {
      window.removeEventListener("learn-english:lookup", onDesktopLookup);
      window.removeEventListener("learn-english:nested-hotkey", onNestedHotkey);
      window.removeEventListener("learn-english:collapse-secondary", onCollapseSecondary);
      window.removeEventListener("learn-english:focus-input", onFocusInput);
    };
  }, [showToast]);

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
    if (hasSecondaryRef.current) {
      handleCloseSecondary();
    }
    setPrimaryQuery({
      text,
      contextSentence: null,
      sourceHint: null,
      nonce: ++nonceRef.current,
    });
  };

  const handleReplayPrimary = () => {
    if (!primaryQuery) {
      return;
    }
    setPrimaryQuery({
      ...primaryQuery,
      nonce: ++nonceRef.current,
    });
  };

  // 右下角拖拽调节悬浮窗宽度与高度（兼容双屏 2400px 宽度上限）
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
    drag.pendingW = Math.max(
      380,
      Math.min(2400, drag.startWidth + (event.screenX - drag.startScreenX)),
    );
    drag.pendingH = Math.max(
      360,
      Math.min(1200, drag.startHeight + (event.screenY - drag.startScreenY)),
    );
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

  const isDualPane = secondaryQuery !== null;
  const isMac = platformName === "macos";
  const launcherActionHint = isMac ? "运行 launch.command" : "双击 launch.vbs";

  const handleOpenAccessibilitySettings = async () => {
    try {
      const res = await window.pywebview?.api?.open_accessibility_settings?.();
      if (!res) {
        showToast("请在 macOS 系统设置的「隐私与安全」中配置划词权限", "warning", 3500);
      } else if (res.executablePath) {
        showToast(
          "如需添加 Python，可按 Command+Shift+G 粘贴已复制的路径",
          "warning",
          4200,
        );
      } else {
        showToast("请在「隐私与安全」中按系统版本配置划词权限", "warning", 3500);
      }
    } catch {
      showToast("请在 macOS 系统设置的「隐私与安全」中配置划词权限", "warning", 3500);
    }
  };

  return (
    <div className="relative flex h-screen w-screen flex-col overflow-hidden border border-slate-200 bg-white">
      <CardHeader
        onLookupText={handleLookupText}
        onReplay={handleReplayPrimary}
        canReplay={Boolean(primaryQuery)}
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
          <code className="font-mono">DEEPSEEK_API_KEY</code> 后重新{launcherActionHint}。
        </div>
      )}

      {backendOnline && !hotkeyActive && (
        <div className="shrink-0 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-800">
          <strong>全局热键未生效：</strong>
          {hotkeyError || `热键 ${hotkeyLabel} 已被其他软件占用。`}
          <span className="ml-1">释放占用后，重新{launcherActionHint}即可自动重启并重新注册。</span>
        </div>
      )}

      {backendOnline && isMac && !accessibilityTrusted && !externalSelectionRead && (
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900">
          <div className="leading-relaxed">
            <strong>无法划词时，请检查 macOS 权限。</strong>{" "}
            macOS 27.3 起，在「系统与App保护覆盖」中为「终端」选取阅读应用。较早版本使用「辅助功能」。
          </div>
          <button
            type="button"
            onClick={handleOpenAccessibilitySettings}
            className="shrink-0 cursor-pointer rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-medium text-white transition-colors hover:bg-amber-700"
          >
            打开权限设置
          </button>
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

      {/* 主屏 + 可选右侧并列延伸子屏（同一窗口内 1x / 2x 扩展） */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <CardPane
          paneRole="primary"
          selectable={true}
          query={primaryQuery}
          session={primarySession}
          fontSize={preferences.fontSize}
          defaultAccent={preferences.accent}
          activeSpeakText={activeSpeakText}
          speechState={speechState}
          supportedTags={supportedTags}
          hotkeyLabel={hotkeyLabel}
          speechStatus={speechStatus}
          lastPayload={lastPayload}
          onSpeak={handleSpeak}
          className="flex-1"
        />

        {isDualPane && (
          <CardPane
            paneRole="secondary"
            selectable={false}
            query={secondaryQuery}
            session={secondarySession}
            fontSize={preferences.fontSize}
            defaultAccent={preferences.accent}
            activeSpeakText={activeSpeakText}
            speechState={speechState}
            supportedTags={supportedTags}
            hotkeyLabel={hotkeyLabel}
            onSpeak={handleSpeak}
            onCloseSecondary={handleCloseSecondary}
            className="flex-1 border-l border-slate-200 bg-slate-50/25"
          />
        )}
      </div>

      {/* 卡片内短暂漂窗提示（超时警示 / 外部词典报错自动消失 / 防重入与选区轻提示） */}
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

      {/* 右下角全局拖拽缩放手柄（单屏/双屏状态下始终锚定于窗口右下角） */}
      <div
        onPointerDown={handleResizePointerDown}
        onPointerMove={handleResizePointerMove}
        onPointerUp={handleResizePointerUp}
        onPointerCancel={handleResizePointerUp}
        title="按住拖动以调整悬浮窗宽高度"
        className="absolute right-0 bottom-0 z-20 flex h-5 w-5 cursor-nwse-resize select-none items-end justify-end p-1 text-slate-400 hover:text-indigo-600"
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
    </div>
  );
}

export default App;
