import type { Accent } from "../types/card";

/** 后端返回的非敏感前端初始化配置 */
export interface BackendConfig {
  font_size: number;
  window_width: number;
  window_height: number;
  default_accent: Accent;
  hotkey: string;
  api_key_configured: boolean;
}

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
 */
export async function* streamLookupFromApi(
  text: string,
  accent: Accent,
  signal: AbortSignal,
): AsyncGenerator<LookupStreamChunk> {
  const resp = await fetch("/api/lookup/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, accent }),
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
 * 调用后端 ``POST /api/speech`` 合成指定英文词句的语音并返回音频 Blob。
 *
 * @param text 标准英文单词或完整英文句子
 * @param accent 目标口音（us / uk）
 */
export async function synthesizeSpeechFromApi(
  text: string,
  accent: Accent,
): Promise<SpeechAudioPayload> {
  const resp = await fetch("/api/speech", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, accent, speed: 1.0 }),
  });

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
