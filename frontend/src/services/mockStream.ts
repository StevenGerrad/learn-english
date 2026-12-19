import type { Accent, MockCardSample } from "../types/card";

/** 阶段 3 前端原型验证使用的 Mock 划词示例集 */
export const MOCK_SAMPLES: MockCardSample[] = [
  {
    id: "remedial",
    label: "单词: remedial",
    queryText: "remedial",
    markdown: `### <speak text="remedial" accent="us">**remedial** \`/rɪˈmiː.di.əl/\`</speak> · \`re-ME-di-al\`

**核心直觉**：源自拉丁语 *remedium*（重新治好），指**为了补救、纠正已发生问题而采取的补救性措施**（而非提前预防）。

- **词根拆解**：\`re-\`（再次） + \`med-\`（照料、医治） + \`-ial\`（形容词后缀）
- **同族亲戚词**：<speak text="remedy" accent="us">remedy</speak>（补救方法） / <speak text="medical" accent="us">medical</speak>（医疗的） / <speak text="meditate" accent="us">meditate</speak>（沉思、调理心神）

---

- **地道例句 1**：<speak text="We took immediate remedial action to replace the defective adapters." accent="us">We took immediate remedial action to replace the defective adapters.</speak>
  我们立即采取了补救措施，更换了有缺陷的适配器。
- **地道例句 2**：<speak text="The university offers remedial courses in mathematics for first-year students." accent="uk">The university offers remedial courses in mathematics for first-year students.</speak>
  这所大学为大一新生开设了数学补习课程。`,
  },
  {
    id: "ubiquitous",
    label: "单词: ubiquitous",
    queryText: "ubiquitous",
    markdown: `### <speak text="ubiquitous" accent="us">**ubiquitous** \`/juːˈbɪk.wɪ.təs/\`</speak> · \`u-BIQ-ui-tous\`

**核心直觉**：像空气或智能手机一样**无处不在、似乎同时出现在每个角落**（比 *everywhere* 更书面、略带感叹色彩）。

- **词源画面**：来自拉丁语 *ubique*（到处、无论何处），与 *where* 的原始疑问词根同源。
- **同族联想**：<speak text="ubiquity" accent="us">ubiquity</speak>（无所不在） / <speak text="omnipresent" accent="us">omnipresent</speak>（近义词：无所不在的）

---

- **地道例句**：<speak text="Coffee shops have become ubiquitous on almost every street corner in the city." accent="us">Coffee shops have become ubiquitous on almost every street corner in the city.</speak>
  咖啡馆几乎已经遍布这座城市的每一个街角。`,
  },
  {
    id: "sentence",
    label: "整句解析",
    queryText: "We took the path of least resistance, which came back to bite us later.",
    markdown: `### <speak text="We took the path of least resistance, which came back to bite us later." accent="us">整句拆解 · 习语表达</speak>

**整句直觉**：我们当时图省事选了最轻松的路，结果后来反噬了我们自己。

- **核心搭配 1**：<speak text="the path of least resistance" accent="us">the path of least resistance</speak> — 阻力最小的路（引申为“图省事、避难就易的做法”）。
- **核心搭配 2**：<speak text="come back to bite someone" accent="us">come back to bite someone</speak> — 事后反过来坑了自己一把。

---

- **替换练习**：<speak text="Skipping unit tests may seem like the path of least resistance, but it always comes back to bite you." accent="us">Skipping unit tests may seem like the path of least resistance, but it always comes back to bite you.</speak>
  跳过单元测试看起来省事，但日后总会反噬回来。`,
  },
];

/**
 * 模拟后端 SSE 流式输出，按自然词块节奏逐段产出 Markdown + `<speak>` 文本。
 *
 * @param fullText 完整目标文本
 * @param signal 用于中断旧流式任务的 AbortSignal
 */
export async function* streamMockMarkdown(
  fullText: string,
  signal: AbortSignal,
): AsyncGenerator<string> {
  // 按 6~14 个字符切片，刻意制造跨 `<speak>` 标签边界的流式场景以验证防闪烁逻辑
  let cursor = 0;
  while (cursor < fullText.length) {
    if (signal.aborted) {
      return;
    }
    const step = 6 + (cursor % 9);
    yield fullText.slice(cursor, cursor + step);
    cursor += step;
    await new Promise((resolve) => setTimeout(resolve, 22));
  }
}

/**
 * 在阶段 4 接入本地 Kokoro TTS 之前，使用浏览器内置 Web Speech API
 * 临时验证点击 `<speak>` 后的语音朗读交互。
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
