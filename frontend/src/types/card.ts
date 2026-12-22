/** 朗读口音标识：美音（us）或英音（uk） */
export type Accent = "us" | "uk";

/** 单次查词请求的完整上下文载荷（供主屏与右侧延伸子屏共用） */
export interface LookupQueryPayload {
  /** 待解析英文单词、短语或句子 */
  text: string;
  /** 可选前后语境原句（含 `[[target]]` 锚点） */
  contextSentence: string | null;
  /** 可选来源窗口提示 */
  sourceHint: string | null;
  /** 递增序号（支持对同一个词重复点击重放） */
  nonce: number;
}

/** 朗读交互状态机：空闲 / 等待后端合成（上限 3 秒）/ 正在播放 */
export type SpeechPlaybackState = "idle" | "loading" | "playing";

/** 悬浮卡片界面偏好设置 */
export interface CardPreferences {
  /** 正文字号（单位：px） */
  fontSize: number;
  /** 当前默认口音 */
  accent: Accent;
}

/** 最近一次触发朗读的契约载荷，用于底部状态栏展示 */
export interface SpeakPayload {
  /** 送往后端 SpeechService 的纯英文文本 */
  text: string;
  /** 朗读口音 */
  accent: Accent;
}

/** 卡片内部短暂漂窗提示（超时警告、外部词典报错或朗读中防重入提示） */
export interface FloatingToast {
  /** 提示唯一递增 ID（用于重置自动隐藏计时器） */
  id: number;
  /** 提示文案 */
  message: string;
  /** 视觉级别：warning=超时提示 | error=后台核验/词典报错 | mini=防重入轻提示 */
  variant: "warning" | "error" | "mini";
}

/** 后台防幻觉核验的裁决结果类型 */
export type AuditVerdict = "verified" | "hallucination" | "enrichable" | "skipped";

/** 后台防幻觉核验与权威内容补充的前端状态机 */
export interface AuditStatusState {
  /** 当前核验阶段 */
  phase:
    | "idle"
    | "running"
    | "verified"
    | "hallucination"
    | "enrichable"
    | "applied"
    | "skipped"
    | "error";
  /** 底栏进度条百分比（0 ~ 100） */
  percent: number;
  /** 底栏简短阶段文案 */
  label: string;
  /** 核验结论摘要 */
  summary: string;
  /** 捕获到的幻觉或事实错误列表 */
  issues: string[];
  /** 可补充的权威高价值内容列表 */
  enrichments: string[];
  /** 修订或补充后的完整 Markdown 正文 */
  revisedMarkdown: string;
  /** 参与核验的权威词典来源列表 */
  sourcesUsed: string[];
  /** 幻觉自动替换剩余倒计时秒数（仅 hallucination 阶段非空） */
  countdownSeconds: number | null;
  /** 已完成替换时的类型标记 */
  appliedKind?: "hallucination" | "enrichable";
}

/** WebView2 注入的桌面原生窗口控制桥接接口 */
export interface PyWebViewApi {
  hide_window: () => Promise<void> | void;
  on_window_blur: () => Promise<boolean> | boolean;
  set_pinned: (pinned: boolean) => Promise<boolean> | boolean;
  is_pinned: () => Promise<boolean> | boolean;
  resize_window: (
    width: number,
    height: number,
  ) => Promise<{ width: number; height: number }> | { width: number; height: number };
  set_expanded_mode?: (
    expanded: boolean,
  ) =>
    | Promise<{ expanded: boolean; width: number; height: number }>
    | { expanded: boolean; width: number; height: number };
  open_accessibility_settings?: () =>
    | Promise<{ trusted: boolean; executablePath: string }>
    | { trusted: boolean; executablePath: string };
}

declare global {
  interface Window {
    pywebview?: {
      api?: PyWebViewApi;
    };
    __LEARN_ENGLISH_PENDING_LOOKUP__?: {
      text?: string;
      contextSentence?: string | null;
      sourceHint?: string | null;
    } | null;
    __LEARN_ENGLISH_PENDING_FOCUS__?: boolean;
  }
}
