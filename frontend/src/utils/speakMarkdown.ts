/**
 * 对流式生成中的 Markdown 文本做安全截断，防止末尾尚未闭合的自定义标签
 * （例如 `<speak`）在 `rehype-raw` 解析时出现原始 HTML 闪烁或标签截断破损。
 *
 * @param raw 截至当前收到的累计流式文本
 * @param tagNames 后端下发的受支持自定义标签列表（默认 `["speak", "tier"]`）
 * @returns 可安全送入 `react-markdown` 渲染的完整片段
 */
export function sanitizeStreamingMarkdown(
  raw: string,
  tagNames: readonly string[] = ["speak", "tier"],
): string {
  let cutIndex = raw.length;
  const lower = raw.toLowerCase();

  for (const tagName of tagNames) {
    const openToken = `<${tagName.toLowerCase()}`;
    const closeToken = `</${tagName.toLowerCase()}>`;
    const lastOpen = lower.lastIndexOf(openToken);
    if (lastOpen === -1) {
      continue;
    }

    const tail = lower.slice(lastOpen);
    if (!tail.includes(closeToken) && lastOpen < cutIndex) {
      cutIndex = lastOpen;
    }
  }

  return cutIndex < raw.length ? raw.slice(0, cutIndex) : raw;
}
