/** 朗读口音标识：美音（us）或英音（uk） */
export type Accent = "us" | "uk";

/** Mock 划词示例数据结构，用于前端阶段独立验证流式排版与点击发音 */
export interface MockCardSample {
  /** 示例唯一标识 */
  id: string;
  /** 面板顶部展示的简短标签 */
  label: string;
  /** 模拟用户划中的英文原文 */
  queryText: string;
  /** 完整的「Markdown + <speak>」流式文本模板 */
  markdown: string;
}

/** 悬浮卡片界面偏好设置 */
export interface CardPreferences {
  /** 正文字号（单位：px） */
  fontSize: number;
  /** 卡片宽度（单位：px） */
  cardWidth: number;
  /** 当前默认口音 */
  accent: Accent;
}

/** 最近一次触发朗读的契约载荷，用于交互层联调验证 */
export interface SpeakPayload {
  /** 送往后端 SpeechService 的纯英文文本 */
  text: string;
  /** 朗读口音 */
  accent: Accent;
}
