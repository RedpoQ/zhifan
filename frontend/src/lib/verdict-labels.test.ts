import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

import { describe, expect, it } from 'vitest'

import {
  UNRECOGNIZED_VERDICT,
  VERDICT_WORDING,
  isVerdictCode,
  judgedVerdictAnswer,
  verdictLabel,
  verdictWordingOf,
} from '@/lib/verdict-labels'

const SRC_ROOT = join(__dirname, '..')

/** 所有学习者可见的裁决措辞：被复制走的就是这几句话。 */
const OWNER_WORDINGS = new Set(
  [...Object.values(VERDICT_WORDING), UNRECOGNIZED_VERDICT].flatMap((wording) =>
    Object.values(wording),
  ),
)

/** 裁决词表的唯一所有者：只有它可以把裁决代码翻成中文。 */
const OWNER = join('lib', 'verdict-labels.ts')

/**
 * 本地的「填一个空」小测结果，不是后端裁决：`correct`/`wrong` 在这里指的是
 * 学习者自己那一次输入是否等于参考答案，没有服务端判定参与。
 */
const LOCAL_SELF_CHECK = join('components', 'workspace-host', 'openui', 'local-learning.tsx')

function sourceFiles(dir: string): string[] {
  const found: string[] = []
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry)
    if (statSync(path).isDirectory()) {
      found.push(...sourceFiles(path))
      continue
    }
    if (!/\.tsx?$/.test(entry)) continue
    if (/\.test\.tsx?$/.test(entry)) continue
    found.push(path)
  }
  return found
}

/**
 * 一份「裁决代码 → 中文」的对象字面量：裁决代码键的值就是所有者文件里的原话。
 *
 * 只看键名不够：`partial` / `unknown` 也是自评、完成确认等别处词表的键，按键名
 * 判断会把 `CompletionConfirmationNotice` 的三态和 `REVIEW_SELF_ASSESSMENT_TEXT`
 * 误判成重复（它们跟裁决无关）。只有「值 = 裁决措辞」才算真的复制了一份词表。
 */
function copiedVerdictWordings(text: string): string[] {
  const pairs = /['"]?(correct|partial|wrong|unknown)['"]?\s*:\s*(['"`])([^'"`\n]*)\2/g
  const copied: string[] = []
  for (const match of text.matchAll(pairs)) {
    if (OWNER_WORDINGS.has(match[3]!)) copied.push(`${match[1]}: ${match[3]}`)
  }
  return copied
}

describe('verdict vocabulary', () => {
  it('has one wording entry per verdict code, and no code renders its own name', () => {
    expect(Object.keys(VERDICT_WORDING).sort()).toEqual(['correct', 'partial', 'unknown', 'wrong'])
    for (const wording of Object.values(VERDICT_WORDING)) {
      for (const text of Object.values(wording)) {
        expect(text).not.toMatch(/[a-z_]{3,}/)
      }
    }
  })

  it('keeps one verdict wording source in the whole frontend', () => {
    const offenders = sourceFiles(SRC_ROOT)
      .map((path) => relative(SRC_ROOT, path))
      .filter((path) => path !== OWNER && path !== LOCAL_SELF_CHECK)
      .map((relativePath) => ({
        path: relativePath,
        copied: copiedVerdictWordings(readFileSync(join(SRC_ROOT, relativePath), 'utf-8')),
      }))
      // 单个重名的键不是词表；两份以上裁决措辞才是把词表复制了一遍。
      .filter((file) => file.copied.length >= 2)
      .map((file) => `${file.path}: ${file.copied.join(' / ')}`)

    expect(offenders).toEqual([])
  })

  it('would still catch a copy-pasted dictionary', () => {
    // 历史形态（`challenge-snapshot.ts` 旧代码）：正是这条门禁要拦的东西。
    expect(
      copiedVerdictWordings("const labels = { correct: '答对', partial: '部分正确', wrong: '答错' }"),
    ).toEqual(['correct: 答对', 'partial: 部分正确', 'wrong: 答错'])
    // 别处词表同名的键不算：值是自评/完成确认，不是裁决措辞。
    expect(
      copiedVerdictWordings("const notes = { partial: '部分记得', unknown: '尚未完成确认' }"),
    ).toEqual([])
  })

  it('never turns an unknown backend code into its own name', () => {
    expect(verdictLabel('superseded')).toBe(UNRECOGNIZED_VERDICT.label)
    expect(verdictWordingOf('PARTIAL')).toBe(UNRECOGNIZED_VERDICT)
    expect(isVerdictCode('PARTIAL')).toBe(false)
  })

  it('separates “not judged” from a verdict the server really made', () => {
    expect(judgedVerdictAnswer('correct')).toBe(VERDICT_WORDING.correct.answer)
    expect(judgedVerdictAnswer('partial')).toBe(VERDICT_WORDING.partial.answer)
    expect(judgedVerdictAnswer('wrong')).toBe(VERDICT_WORDING.wrong.answer)
    expect(judgedVerdictAnswer('unknown')).toBeNull()
  })
})
