/** 从左侧主屏 DOM 选区提取的延伸查阅结果 */
export interface PrimarySelectionExtract {
  /** 选中的英文单词、词组或句子 */
  text: string;
  /** 所在段落前后最多 30 词的锚定语境（含 `[[selected]]`） */
  contextSentence: string | null;
}

/**
 * 裁剪前后最多 ``windowWords`` 个词并用 ``[[selected]]`` 标出目标片段。
 */
function buildContextWindow(
  paragraph: string,
  selected: string,
  windowWords = 30,
): string | null {
  const cleanPara = paragraph.replace(/\s+/g, " ").trim();
  const cleanSel = selected.replace(/\s+/g, " ").trim();
  if (!cleanPara || !cleanSel || cleanPara.length <= cleanSel.length + 4) {
    return null;
  }

  const idx = cleanPara.toLowerCase().indexOf(cleanSel.toLowerCase());
  if (idx === -1) {
    return null;
  }

  const before = cleanPara.slice(0, idx).trim();
  const matched = cleanPara.slice(idx, idx + cleanSel.length);
  const after = cleanPara.slice(idx + cleanSel.length).trim();

  const beforeWords = before ? before.split(" ") : [];
  const afterWords = after ? after.split(" ") : [];
  const prefix = beforeWords.slice(-windowWords).join(" ");
  const suffix = afterWords.slice(0, windowWords).join(" ");

  return [prefix, `[[${matched}]]`, suffix].filter(Boolean).join(" ").trim();
}

/**
 * 仅从左侧主屏容器 `[data-pane="primary"]` 内读取当前 DOM 选区及其所在段落上下文。
 * 若选区为空或不在主屏容器内，返回 `null`（严格防止右侧子屏再次嵌套触发）。
 */
export function readPrimaryPaneSelection(): PrimarySelectionExtract | null {
  const selection = window.getSelection();
  if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
    return null;
  }

  const selectedText = selection.toString().replace(/\s+/g, " ").trim();
  if (!selectedText) {
    return null;
  }

  const anchorEl =
    selection.anchorNode instanceof Element
      ? selection.anchorNode
      : selection.anchorNode?.parentElement ?? null;
  const focusEl =
    selection.focusNode instanceof Element
      ? selection.focusNode
      : selection.focusNode?.parentElement ?? null;

  const anchorPane = anchorEl?.closest("[data-pane]");
  const focusPane = focusEl?.closest("[data-pane]");
  if (
    anchorPane?.getAttribute("data-pane") !== "primary" ||
    focusPane?.getAttribute("data-pane") !== "primary"
  ) {
    return null;
  }

  const blockEl = anchorEl?.closest("p, li, h3, blockquote");
  const paragraphText = blockEl?.textContent ?? "";
  const contextSentence = buildContextWindow(paragraphText, selectedText, 30);

  return {
    text: selectedText,
    contextSentence,
  };
}
