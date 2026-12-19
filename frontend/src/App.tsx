import { useCallback, useEffect, useRef, useState } from "react";
import { CardHeader } from "./components/CardHeader";
import { CardViewer } from "./components/CardViewer";
import {
  fetchBackendConfig,
  streamLookupFromApi,
  synthesizeSpeechFromApi,
} from "./services/apiClient";
import {
  MOCK_SAMPLES,
  speakWithBrowserFallback,
  streamMockMarkdown,
} from "./services/mockStream";
import type { Accent, CardPreferences, SpeakPayload } from "./types/card";

/**
 * 悬浮学习卡片主入口：自动连接本地 FastAPI 后端，并在无后端或未配置密钥时支持离线示例预览。
 */
export function App() {
  const [selectedSampleId, setSelectedSampleId] = useState<string | null>(
    MOCK_SAMPLES[0].id,
  );
  const [liveQueryText, setLiveQueryText] = useState<string | null>(null);
  const [replayNonce, setReplayNonce] = useState<number>(0);
  const [markdown, setMarkdown] = useState<string>("");
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [activeSpeakText, setActiveSpeakText] = useState<string | null>(null);
  const [lastPayload, setLastPayload] = useState<SpeakPayload | null>(null);
  const [speechStatus, setSpeechStatus] = useState<string>("");
  const [backendOnline, setBackendOnline] = useState<boolean>(false);
  const [apiKeyConfigured, setApiKeyConfigured] = useState<boolean>(false);
  const [hotkeyLabel, setHotkeyLabel] = useState<string>("Alt+Q");
  const [showStartupNotice, setShowStartupNotice] = useState<boolean>(true);
  const [preferences, setPreferences] = useState<CardPreferences>({
    fontSize: 15,
    cardWidth: 500,
    accent: "us",
  });

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);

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
      setPreferences((prev) => ({
        ...prev,
        fontSize: cfg.font_size,
        cardWidth: Math.min(620, Math.max(400, cfg.window_width)),
        accent: cfg.default_accent,
      }));
    });

    const params = new URLSearchParams(window.location.search);
    const initialText = params.get("text")?.trim();
    if (initialText) {
      setSelectedSampleId(null);
      setLiveQueryText(initialText);
    }

    return () => {
      mounted = false;
    };
  }, []);

  // 监听 Windows 桌面壳通过 Alt+Q 派发的自定义划词事件
  useEffect(() => {
    const onDesktopLookup = (event: Event) => {
      const custom = event as CustomEvent<{ text?: string }>;
      const text = custom.detail?.text?.trim();
      if (!text) {
        return;
      }
      setSelectedSampleId(null);
      setLiveQueryText(text);
      setReplayNonce((n) => n + 1);
    };

    window.addEventListener("learn-english:lookup", onDesktopLookup);
    return () => {
      window.removeEventListener("learn-english:lookup", onDesktopLookup);
    };
  }, []);

  const currentSample =
    MOCK_SAMPLES.find((item) => item.id === selectedSampleId) ?? MOCK_SAMPLES[0];
  const displayQueryText = liveQueryText ?? currentSample.queryText;

  // 执行流式卡片渲染（实时后端 SSE 或本地 Mock 流）
  useEffect(() => {
    const controller = new AbortController();
    setMarkdown("");
    setErrorMessage(null);
    setIsStreaming(true);

    (async () => {
      try {
        if (liveQueryText !== null) {
          for await (const chunk of streamLookupFromApi(
            liveQueryText,
            preferences.accent,
            controller.signal,
          )) {
            if (controller.signal.aborted) {
              return;
            }
            if (chunk.delta) {
              setMarkdown((prev) => prev + chunk.delta);
            }
          }
        } else {
          for await (const delta of streamMockMarkdown(
            currentSample.markdown,
            controller.signal,
          )) {
            if (controller.signal.aborted) {
              return;
            }
            setMarkdown((prev) => prev + delta);
          }
        }
      } catch (err) {
        if (controller.signal.aborted) {
          return;
        }
        const message = err instanceof Error ? err.message : "流式加载失败";
        setErrorMessage(message);
      } finally {
        if (!controller.signal.aborted) {
          setIsStreaming(false);
        }
      }
    })();

    return () => {
      controller.abort();
    };
  }, [liveQueryText, currentSample, preferences.accent, replayNonce]);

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

  const handleSpeak = useCallback(
    async (text: string, accent: Accent) => {
      setActiveSpeakText(text);
      setLastPayload({ text, accent });
      stopCurrentAudio();

      if (backendOnline) {
        try {
          const audio = await synthesizeSpeechFromApi(text, accent);
          const url = URL.createObjectURL(audio.blob);
          audioUrlRef.current = url;
          const player = new Audio(url);
          audioRef.current = player;
          setSpeechStatus(
            `${audio.engine} (${accent.toUpperCase()}) · ${
              audio.cacheHit ? "cache: hit" : "cache: miss"
            }`,
          );
          player.onended = () => {
            setActiveSpeakText((prev) => (prev === text ? null : prev));
          };
          player.onerror = () => {
            setActiveSpeakText((prev) => (prev === text ? null : prev));
          };
          await player.play();
          return;
        } catch (err) {
          const msg = err instanceof Error ? err.message : "后端语音不可用";
          setSpeechStatus(`回退浏览器语音（${msg}）`);
        }
      }

      speakWithBrowserFallback(text, accent, () => {
        setActiveSpeakText((prev) => (prev === text ? null : prev));
      });
    },
    [backendOnline, stopCurrentAudio],
  );

  const handleLookupText = (text: string) => {
    setShowStartupNotice(false);
    setSelectedSampleId(null);
    setLiveQueryText(text);
    setReplayNonce((n) => n + 1);
  };

  const handleSelectSample = (sampleId: string) => {
    setLiveQueryText(null);
    setSelectedSampleId(sampleId);
    setReplayNonce((n) => n + 1);
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center p-4 sm:p-6">
      <section
        className="overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xl transition-[width] duration-200"
        style={{ width: `${preferences.cardWidth}px`, maxWidth: "100%" }}
      >
        <CardHeader
          samples={MOCK_SAMPLES}
          selectedSampleId={selectedSampleId}
          onSelectSample={handleSelectSample}
          onLookupText={handleLookupText}
          onReplay={() => setReplayNonce((n) => n + 1)}
          backendOnline={backendOnline}
          apiKeyConfigured={apiKeyConfigured}
          hotkeyLabel={hotkeyLabel}
          preferences={preferences}
          onChangePreferences={setPreferences}
        />

        {backendOnline && showStartupNotice && (
          <div className="flex items-start justify-between gap-2 border-b border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-800">
            <span>
              <strong>learn-english 已在后台启动成功！</strong>
              选中英文按 <kbd className="rounded bg-emerald-100 px-1 font-mono">{hotkeyLabel.toUpperCase()}</kbd> 即可划词解析；关闭窗口将自动最小化到系统托盘。
              {!apiKeyConfigured && (
                <span className="ml-1 text-amber-700">
                  （提示：请在项目根目录 <code className="font-mono">.env</code> 中填入 <code className="font-mono">DEEPSEEK_API_KEY</code>）
                </span>
              )}
            </span>
            <button
              type="button"
              onClick={() => setShowStartupNotice(false)}
              title="关闭提示"
              className="cursor-pointer rounded px-1 text-emerald-600 hover:bg-emerald-100 hover:text-emerald-900"
            >
              ×
            </button>
          </div>
        )}

        {errorMessage && (
          <div className="border-b border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-700">
            {errorMessage}
          </div>
        )}

        <div className="max-h-[68vh] overflow-y-auto">
          <CardViewer
            markdown={markdown}
            isStreaming={isStreaming}
            fontSize={preferences.fontSize}
            defaultAccent={preferences.accent}
            activeText={activeSpeakText}
            onSpeak={handleSpeak}
          />
        </div>

        <footer className="flex items-center justify-between border-t border-slate-100 bg-slate-50/70 px-4 py-2 text-[11px] text-slate-500">
          <span className="truncate">
            划词原文：<strong className="text-slate-700">{displayQueryText}</strong>
          </span>
          <span className="ml-3 shrink-0 font-mono">
            {speechStatus ||
              (lastPayload
                ? `TTS(${lastPayload.accent}): "${lastPayload.text.slice(0, 24)}${
                    lastPayload.text.length > 24 ? "..." : ""
                  }"`
                : "点击任意 🔊 英文片段即可试听")}
          </span>
        </footer>
      </section>
    </main>
  );
}

export default App;
