import { useCallback, useEffect, useState } from "react";
import { CardHeader } from "./components/CardHeader";
import { CardViewer } from "./components/CardViewer";
import {
  MOCK_SAMPLES,
  speakWithBrowserFallback,
  streamMockMarkdown,
} from "./services/mockStream";
import type { Accent, CardPreferences, SpeakPayload } from "./types/card";

/**
 * 悬浮学习卡片主入口（阶段 3 前端交互验证原型）。
 */
export function App() {
  const [selectedSampleId, setSelectedSampleId] = useState<string>(
    MOCK_SAMPLES[0].id,
  );
  const [replayNonce, setReplayNonce] = useState<number>(0);
  const [markdown, setMarkdown] = useState<string>("");
  const [isStreaming, setIsStreaming] = useState<boolean>(false);
  const [activeSpeakText, setActiveSpeakText] = useState<string | null>(null);
  const [lastPayload, setLastPayload] = useState<SpeakPayload | null>(null);
  const [preferences, setPreferences] = useState<CardPreferences>({
    fontSize: 15,
    cardWidth: 500,
    accent: "us",
  });

  const currentSample =
    MOCK_SAMPLES.find((item) => item.id === selectedSampleId) ?? MOCK_SAMPLES[0];

  useEffect(() => {
    const controller = new AbortController();
    setMarkdown("");
    setIsStreaming(true);

    (async () => {
      for await (const delta of streamMockMarkdown(
        currentSample.markdown,
        controller.signal,
      )) {
        if (controller.signal.aborted) {
          return;
        }
        setMarkdown((prev) => prev + delta);
      }
      if (!controller.signal.aborted) {
        setIsStreaming(false);
      }
    })();

    return () => {
      controller.abort();
    };
  }, [currentSample, replayNonce]);

  const handleSpeak = useCallback((text: string, accent: Accent) => {
    setActiveSpeakText(text);
    setLastPayload({ text, accent });
    speakWithBrowserFallback(text, accent, () => {
      setActiveSpeakText((prev) => (prev === text ? null : prev));
    });
  }, []);

  return (
    <main className="flex min-h-screen flex-col items-center justify-center p-6">
      <section
        className="overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xl transition-[width] duration-200"
        style={{ width: `${preferences.cardWidth}px`, maxWidth: "100%" }}
      >
        <CardHeader
          samples={MOCK_SAMPLES}
          selectedSampleId={currentSample.id}
          onSelectSample={(id) => setSelectedSampleId(id)}
          onReplay={() => setReplayNonce((n) => n + 1)}
          preferences={preferences}
          onChangePreferences={setPreferences}
        />

        <div className="max-h-[70vh] overflow-y-auto">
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
            划词原文：<strong className="text-slate-700">{currentSample.queryText}</strong>
          </span>
          <span className="ml-3 shrink-0 font-mono">
            {lastPayload
              ? `TTS(${lastPayload.accent}): "${lastPayload.text.slice(0, 28)}${
                  lastPayload.text.length > 28 ? "..." : ""
                }"`
              : "点击任意 🔊 英文片段即可试听"}
          </span>
        </footer>
      </section>
    </main>
  );
}

export default App;
