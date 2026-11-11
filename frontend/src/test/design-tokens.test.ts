import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

/**
 * 设计 token 门禁：样式里引用的每个自定义属性都必须有人定义。
 *
 * 缺陷背景（`.logs/AUDIT_UX_20261112.md` F2）：`--destructive` 与
 * `--muted-ink` 从未定义。CSS 里「颜色: var(--未定义名字)」在计算值阶段
 * 失效，`color` 又是继承属性 → 错误提示与次要说明直接退化成父级正文色，
 * 层级消失，而浏览器、lint、类型检查都不会报错。
 *
 * 定义可以来自两处，二者都算「有人定义」：
 * - `src/**\/*.css` 里的自定义属性声明；
 * - TS/TSX 里内联 style 对象上的自定义属性键。
 *
 * 使用面覆盖 `src` 全部源码与样式（含测试里写死的类名），所以新写一个不存在的
 * token 名会立刻变红。
 */

const SRC_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

const USAGE = /var\(--([a-zA-Z0-9-]+)\)/g
// CSS 声明：行内、块内、`@theme`/`:root` 内都是同一个形状，取冒号前的名字。
const CSS_DEFINITION = /(?:^|[\s;{])--([a-zA-Z0-9-]+)\s*:/g
// 内联 style 对象的键（引号可省）：形如「引号 + 名字 + 引号 + 冒号」。
const INLINE_DEFINITION = /(?<![\w-])--([a-zA-Z0-9-]+)(?=['"]\s*:)/g

function listFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = path.join(dir, entry)
    return statSync(full).isDirectory() ? listFiles(full) : [full]
  })
}

function relative(file: string): string {
  return path.relative(SRC_ROOT, file).split(path.sep).join('/')
}

function collectNames(text: string, pattern: RegExp): string[] {
  const names: string[] = []
  for (const match of text.matchAll(pattern)) {
    if (match[1]) names.push(match[1])
  }
  return names
}

const sourceFiles = listFiles(SRC_ROOT).filter((file) => /\.(css|ts|tsx)$/.test(file))

const defined = new Set<string>()
for (const file of sourceFiles) {
  const text = readFileSync(file, 'utf-8')
  if (file.endsWith('.css')) {
    collectNames(text, CSS_DEFINITION).forEach((name) => defined.add(name))
  } else {
    collectNames(text, INLINE_DEFINITION).forEach((name) => defined.add(name))
  }
}

const usageSites = new Map<string, string[]>()
for (const file of sourceFiles) {
  const text = readFileSync(file, 'utf-8')
  text.split('\n').forEach((line, index) => {
    for (const name of collectNames(line, USAGE)) {
      const site = `${relative(file)}:${index + 1}`
      usageSites.set(name, [...(usageSites.get(name) ?? []), site])
    }
  })
}

describe('design tokens', () => {
  it('finds the token definitions it is supposed to guard (sanity check)', () => {
    // 没有这两条，下面的断言只是因为「一个 token 都没扫到」而空跑通过。
    expect(defined.has('error-text')).toBe(true)
    expect(defined.has('secondary')).toBe(true)
    expect(usageSites.size).toBeGreaterThan(10)
  })

  it('every custom property referenced under src/ is defined somewhere', () => {
    const undefinedTokens = [...usageSites.keys()]
      .filter((name) => !defined.has(name))
      .sort()
      .map((name) => `${name} → ${(usageSites.get(name) ?? []).join(', ')}`)

    expect(undefinedTokens).toEqual([])
  })
})
