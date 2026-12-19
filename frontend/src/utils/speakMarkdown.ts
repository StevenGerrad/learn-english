/**
 * 对流式生成中的 Markdown 文本做安全截断，防止末尾尚未闭合的 `<speak` 标签
 * 在 `rehype-raw` 解析时出现原始 HTML 闪烁或标签截断破损。
 *
 * @param raw 截至当前收到的累计流式文本
 * @returns 可安全送入 `react-markdown` 渲染的完整片段
 */
export function sanitizeStreamingMarkdown(raw: string): string {
  const lastOpenSpeak = raw.lastIndexOf("<speak");
  if (lastOpenSpeak === -1) {
    return raw;
  }

  const tail = raw.slice(lastOpenSpeak);
  // 若末尾存在未闭合的 <speak ...>...</speak>，则暂时隐藏该未完成标签，等待后续分片补全
  if (!tail.includes("</speak>")) {
    return raw.slice(0, lastOpenSpeak);
  }

  return raw;
}
