/**
 * 坑点笔记正文的**唯一解析/追加/删除规则**（#216 P4）。
 *
 * 存储就是线程绑定的那份笔记 `bodyMarkdown`（后端 `note_revisions` 里的事实）：
 * 这里不新增实体、不落第二份数据。为了让「回跳原文」在刷新之后仍然成立，锚点写成
 * 正文里的一行**可见文字**（`出处：原文第 3 页 · 段落 chunk-7`），而不是只有内存里
 * 存在的对象——笔记重新读回来时按同一套规则解析即可。
 *
 * 结构规则（一处定义）：
 * - 一个条目 = 一个非空的连续文本块（由空行分隔）；
 * - 条目内的 `出处：…` 行是锚点，不属于用户可见正文；
 * - 条目可以带列表符号（`- ` / `* 1. ` 等），显示时去掉。
 *
 * 解析失败不猜：认不出锚点行就当这个条目没有锚点（不编页码）。
 */
import { anchorLabel, type PitfallAnchor } from './selection'

export type PitfallEntry = {
  /** 稳定到本次解析的块序号；删除时按它定位。 */
  id: string
  text: string
  anchor: PitfallAnchor | null
}

/** 锚点行的前缀（唯一副本）。 */
export const PITFALL_ANCHOR_PREFIX = '出处：'

/** 一行锚点文字，例如 `出处：原文第 3 页 · 段落 chunk-7`。没有锚点时返回 `null`。 */
export function pitfallAnchorLine(anchor: PitfallAnchor | null): string | null {
  const label = anchor ? anchorLabel(anchor) : null
  return label ? `${PITFALL_ANCHOR_PREFIX}${label}` : null
}

function parseAnchorLine(line: string): PitfallAnchor {
  const page = /原文第\s*(\d+)\s*页/.exec(line)
  const chunk = /段落\s*(\S+)/.exec(line)
  return {
    page: page ? Number(page[1]) : null,
    chunkId: chunk ? chunk[1]!.trim() : null,
  }
}

function isAnchorLine(line: string): boolean {
  return line.trim().startsWith(PITFALL_ANCHOR_PREFIX)
}

function stripListMarker(line: string): string {
  return line.replace(/^\s*(?:[-*+]|\d+[.)])\s+/, '')
}

function splitBlocks(markdown: string): string[][] {
  const blocks: string[][] = []
  let current: string[] = []
  for (const line of markdown.split(/\r?\n/)) {
    if (line.trim()) {
      current.push(line)
      continue
    }
    if (current.length > 0) {
      blocks.push(current)
      current = []
    }
  }
  if (current.length > 0) blocks.push(current)
  return blocks
}

function isHeadingOnlyBlock(lines: string[]): boolean {
  return lines.every((line) => /^\s*#{1,6}\s+\S/.test(line))
}

/** 把笔记正文解析成扁平条目流。空正文或纯 Markdown 标题块不计入条目。 */
export function parsePitfallEntries(markdown: string): PitfallEntry[] {
  return splitBlocks(markdown).flatMap((lines, index) => {
    if (isHeadingOnlyBlock(lines)) return []
    const anchorLine = lines.find(isAnchorLine)
    const text = lines
      .filter((line) => !isAnchorLine(line))
      .map(stripListMarker)
      .join('\n')
      .trim()
    if (!text) return []
    return [
      {
        id: String(index),
        text,
        anchor: anchorLine ? parseAnchorLine(anchorLine) : null,
      },
    ]
  })
}

/**
 * 练习题记入笔记时的条目正文（唯一拼法，不含内部 ID）。
 *
 * 题干与要点一起构成该条目的可见身份：题干相似但要点不同的题不会互相误判。
 */
export function practicePitfallEntryText(prompt: string, takeaway: string): string {
  return `【练习复盘】${prompt.trim()}\n要点：${takeaway.trim()}`
}

/**
 * 正文里是否已有某条完全相同的坑点条目（按解析后的整块文本精确比较）。
 *
 * 只读、不清理历史重复：用于把「已记入」与当前笔记内容对齐，不靠模糊关键词，
 * 也不改写用户已经编辑好的其它段落。用户删掉该块之后这里自然返回 false。
 */
export function hasPitfallEntry(markdown: string, text: string): boolean {
  const target = text.trim()
  if (!target) return false
  return parsePitfallEntries(markdown).some((entry) => entry.text === target)
}

/** 追加一条条目（可带锚点行）。 */
export function appendPitfallEntry(
  markdown: string,
  input: { text: string; anchor?: PitfallAnchor | null },
): string {
  const text = input.text.trim()
  if (!text) return markdown
  const anchorLine = pitfallAnchorLine(input.anchor ?? null)
  const block = anchorLine ? `- ${text}\n  ${anchorLine}` : `- ${text}`
  return markdown.trim() ? `${markdown.trimEnd()}\n\n${block}` : block
}

/** 删除某个条目（按 {@link parsePitfallEntries} 的 id 定位），保留其它块原样。 */
export function removePitfallEntry(markdown: string, entryId: string): string {
  const kept = splitBlocks(markdown).filter((_, index) => String(index) !== entryId)
  return kept.map((lines) => lines.join('\n')).join('\n\n')
}

/**
 * 「按我的笔记考我」的 prompt（唯一副本）。
 *
 * 明确只依据用户笔记、要求逐条指出漏洞并反向出题。带笔记正文是必要的：模型读的
 * 必须是用户已经保存的这段文字，而不是它自己猜的主题。
 */
const NOTE_QUIZ_PROMPT_HEADER = [
  '下面是我这份学习笔记的正文。请只依据它来考我：',
  '',
  '1. 先挑出 3 处最可能是我没想清楚的地方（说得越具体越好，指出我漏了哪个条件或边界）；',
  '2. 再针对每一处反向出一道小题考我，题目要能答错；',
  '3. 先不要给答案，等我答完再判。',
  '',
  '我的笔记正文：',
].join('\n')

export const NOTE_QUIZ_BUBBLE_DISPLAY = '请根据我刚写的坑点笔记出几道易错题考我'

export function noteQuizPrompt(markdown: string): string {
  return `${NOTE_QUIZ_PROMPT_HEADER}\n\n${markdown.trim()}`
}

/**
 * 用户聊天气泡的显示文案：隐藏工程 Prompt 模板，保留原始文本用于真实发送与落库。
 */
export function displayUserAgentMessage(content: string): string {
  if (content.startsWith(NOTE_QUIZ_PROMPT_HEADER)) {
    return NOTE_QUIZ_BUBBLE_DISPLAY
  }
  return content
}
