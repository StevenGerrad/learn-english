import type { Accent, AuditVerdict } from "../types/card";

/** 后端返回的非敏感前端初始化配置 */
export interface BackendConfig {
  font_size: number;
  window_width: number;
  window_height: number;
  default_accent: Accent;
  hotkey: string;
  hotkey_label?: string;
  platform?: string;
  accessibility_trusted?: boolean;
  hotkey_active: boolean;
  hotkey_error: string | null;
  supported_tags: string[];
  api_key_configured: boolean;
  grounding_enabled: boolean;
  hallucination_countdown_seconds: number;
}

/** 后台防幻觉核验 SSE 流推送的事件联合类型 */
export type AuditStreamEvent =
  | {
      type: "progress";
      stage: string;
      percent: number;
      label: string;
      sourcesUsed?: string[];
    }
  | {
      type: "warning";
      sourceId: string;
      sourceName: string;
      transport: string;
      message: string;
    }
  | {
      type: "result";
      verdict: AuditVerdict;
      summary: string;
      issues: string[];
      enrichments: string[];
      revisedMarkdown: string;
      sourcesUsed: string[];
    }
  | {
      type: "error";
      message: string;
    };

/** 单次流式 SSE 查词分片 */
export interface LookupStreamChunk {
  delta: string;
  done: boolean;
  traceId?: string;
}

/** 后端语音合成返回结果 */
export interface SpeechAudioPayload {
  blob: Blob;
  engine: string;
  cacheHit: boolean;
  traceId: string;
}

/**
 * 查询本地后端是否在线，并拉取默认字号、窗口宽度、热键与密钥状态。
 */
export async function fetchBackendConfig(): Promise<BackendConfig | null> {
  try {
    const resp = await fetch("/api/config", { method: "GET" });
    if (!resp.ok) {
      return null;
    }
    return (await resp.json()) as BackendConfig;
  } catch {
    return null;
  }
}

/**
 * 调用后端 ``POST /api/lookup/stream`` SSE 接口流式接收划词学习卡片分片。
 *
 * @param text 待解析英文单词、短语或句子
 * @param accent 默认口音（us / uk）
 * @param signal 用于中止旧请求的 AbortSignal
 * @param options 可选上下文语境与来源窗口提示
 */
export async function* streamLookupFromApi(
  text: string,
  accent: Accent,
  signal: AbortSignal,
  options?: {
    contextSentence?: string | null;
    sourceHint?: string | null;
  },
): AsyncGenerator<LookupStreamChunk> {
  const resp = await fetch("/api/lookup/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text,
      accent,
      context_sentence: options?.contextSentence ?? null,
      source_hint: options?.sourceHint ?? null,
    }),
    signal,
  });

  if (!resp.ok || !resp.body) {
    throw new Error(`查词请求失败（HTTP ${resp.status}）`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });

    // SSE 事件帧以双换行分隔
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      if (!frame.trim()) {
        continue;
      }
      let eventName = "message";
      const dataLines: string[] = [];

      for (const rawLine of frame.split(/\r?\n/)) {
        if (rawLine.startsWith("event:")) {
          eventName = rawLine.slice(6).trim();
        } else if (rawLine.startsWith("data:")) {
          dataLines.push(rawLine.slice(5).trim());
        }
      }

      if (dataLines.length === 0) {
        continue;
      }

      const payload = JSON.parse(dataLines.join("\n")) as {
        delta?: string;
        message?: string;
        trace_id?: string;
      };

      if (eventName === "error") {
        throw new Error(payload.message ?? "后端流式查词返回错误");
      }
      if (eventName === "done") {
        yield { delta: "", done: true, traceId: payload.trace_id };
        return;
      }
      if (payload.delta) {
        yield { delta: payload.delta, done: false, traceId: payload.trace_id };
      }
    }
  }
}

/**
 * 调用后端 ``POST /api/lookup/audit`` SSE 接口，接收后台词典检索进度、单源异常告警与防幻觉裁决。
 *
 * @param params 核验请求入参（查询词、首轮完整卡片 Markdown 与可选语境）
 * @param signal 用于切换新词时立即中止旧核验的 AbortSignal
 */
export async function* streamLookupAuditFromApi(
  params: {
    text: string;
    draftMarkdown: string;
    accent: Accent;
    contextSentence?: string | null;
  },
  signal: AbortSignal,
): AsyncGenerator<AuditStreamEvent> {
  const resp = await fetch("/api/lookup/audit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text: params.text,
      draft_markdown: params.draftMarkdown,
      accent: params.accent,
      context_sentence: params.contextSentence ?? null,
    }),
    signal,
  });

  if (!resp.ok || !resp.body) {
    throw new Error(`后台核验请求失败（HTTP ${resp.status}）`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      if (!frame.trim()) {
        continue;
      }
      let eventName = "message";
      const dataLines: string[] = [];

      for (const rawLine of frame.split(/\r?\n/)) {
        if (rawLine.startsWith("event:")) {
          eventName = rawLine.slice(6).trim();
        } else if (rawLine.startsWith("data:")) {
          dataLines.push(rawLine.slice(5).trim());
        }
      }
      if (dataLines.length === 0) {
        continue;
      }

      const payload = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;

      if (eventName === "progress") {
        yield {
          type: "progress",
          stage: String(payload.stage ?? ""),
          percent: Number(payload.percent ?? 0),
          label: String(payload.label ?? ""),
          sourcesUsed: Array.isArray(payload.sources_used)
            ? payload.sources_used.map(String)
            : undefined,
        };
      } else if (eventName === "warning") {
        yield {
          type: "warning",
          sourceId: String(payload.source_id ?? ""),
          sourceName: String(payload.source_name ?? "外部词典"),
          transport: String(payload.transport ?? ""),
          message: String(payload.message ?? "外部词典渠道不可用"),
        };
      } else if (eventName === "result") {
        yield {
          type: "result",
          verdict: (payload.verdict as AuditVerdict) ?? "verified",
          summary: String(payload.summary ?? ""),
          issues: Array.isArray(payload.issues) ? payload.issues.map(String) : [],
          enrichments: Array.isArray(payload.enrichments)
            ? payload.enrichments.map(String)
            : [],
          revisedMarkdown: String(payload.revised_markdown ?? ""),
          sourcesUsed: Array.isArray(payload.sources_used)
            ? payload.sources_used.map(String)
            : [],
        };
        return;
      } else if (eventName === "error") {
        yield {
          type: "error",
          message: String(payload.message ?? "后台防幻觉核验异常"),
        };
        return;
      }
    }
  }
}

/** 语音合成等待超时（超过 3 秒）时抛出的前端专属异常 */
export class SpeechTimeoutClientError extends Error {
  constructor(message = "读音生成超时（超过 3 秒），请稍后重试") {
    super(message);
    this.name = "SpeechTimeoutClientError";
  }
}

/**
 * 调用后端 ``POST /api/speech`` 合成指定英文词句的语音并返回音频 Blob（默认 3 秒超时）。
 *
 * @param text 标准英文单词或完整英文句子
 * @param accent 目标口音（us / uk）
 * @param timeoutMs 最长阻塞等待毫秒数（默认 3000ms）
 */
export async function synthesizeSpeechFromApi(
  text: string,
  accent: Accent,
  timeoutMs = 3000,
): Promise<SpeechAudioPayload> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  let resp: Response;
  try {
    resp = await fetch("/api/speech", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, accent, speed: 1.0 }),
      signal: controller.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new SpeechTimeoutClientError();
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
  }

  if (resp.status === 504) {
    let detail = "读音生成超时（超过 3 秒），请稍后重试";
    try {
      const errJson = (await resp.json()) as { detail?: string };
      if (errJson.detail) {
        detail = errJson.detail;
      }
    } catch {
      // 忽略非 JSON 错误体
    }
    throw new SpeechTimeoutClientError(detail);
  }

  if (!resp.ok) {
    let detail = `语音合成失败（HTTP ${resp.status}）`;
    try {
      const errJson = (await resp.json()) as { detail?: string };
      if (errJson.detail) {
        detail = errJson.detail;
      }
    } catch {
      // 忽略非 JSON 错误体
    }
    throw new Error(detail);
  }

  const blob = await resp.blob();
  return {
    blob,
    engine: resp.headers.get("X-Speech-Engine") ?? "unknown",
    cacheHit: resp.headers.get("X-Cache-Hit") === "true",
    traceId: resp.headers.get("X-Trace-Id") ?? "",
  };
}

/**
 * 后端语音接口不可用时的浏览器原生 Web Speech 紧急兜底朗读。
 *
 * @param text 待朗读的纯英文文本
 * @param accent 目标口音（us / uk）
 * @param onDone 朗读结束或中断回调
 */
export function speakWithBrowserFallback(
  text: string,
  accent: Accent,
  onDone: () => void,
): void {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) {
    onDone();
    return;
  }

  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = accent === "uk" ? "en-GB" : "en-US";
  utterance.rate = 0.98;
  utterance.onend = onDone;
  utterance.onerror = onDone;
  window.speechSynthesis.speak(utterance);
}
