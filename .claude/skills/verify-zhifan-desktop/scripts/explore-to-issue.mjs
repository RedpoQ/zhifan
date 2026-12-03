#!/usr/bin/env node
/**
 * Turn one recorded exploration obstacle into an issue draft on stdout.
 *
 * It never calls GitHub and never creates anything: the draft is for a human to
 * read, edit, and paste. Auto-filing would turn one exploratory walk into a pile
 * of low-signal issues, which is the opposite of what the template is for.
 *
 *   explore-to-issue.mjs <run-dir> [--obstacle <n>] [--repo <path>]
 *
 * Without `--obstacle` it lists what the run recorded and exits 0.
 */

import { readFile } from 'node:fs/promises'
import path from 'node:path'

const CATEGORY_GUIDE = {
  'cannot-complete': {
    label: '无法完成',
    titlePrefix: '[阻断]',
    body: '走到这一步就没有继续的路径了。',
  },
  'needs-guessing': {
    label: '需要猜',
    titlePrefix: '[可用性]',
    body: '界面没有给出决定下一步所需的信息，只能靠试。',
  },
  'copy-unclear': {
    label: '文案看不懂',
    titlePrefix: '[文案]',
    body: '文字都在，但读不出它要用户做什么。',
  },
  'visual-anomaly': {
    label: '视觉异常',
    titlePrefix: '[视觉]',
    body: '重叠、截断、闪动或对齐错位。',
  },
  'needs-model': {
    label: '需要模型',
    titlePrefix: '[依赖模型]',
    body: '这条路径只有在配置了 Provider 之后才能继续。',
  },
}

const args = process.argv.slice(2)
const runDir = args.find((arg) => !arg.startsWith('--'))
if (!runDir) {
  console.error('usage: explore-to-issue.mjs <run-dir> [--obstacle <n>]')
  process.exit(2)
}
const obstacleFlag = args.indexOf('--obstacle')
const wanted = obstacleFlag >= 0 ? Number(args[obstacleFlag + 1]) : null
const repoFlag = args.indexOf('--repo')
const repo = repoFlag >= 0 ? path.resolve(args[repoFlag + 1]) : null

const machinePath = path.join(path.resolve(runDir), 'evidence/explore/exploration.json')
let record
try {
  record = JSON.parse(await readFile(machinePath, 'utf8'))
} catch (error) {
  console.error(`cannot read ${machinePath}: ${error.message}`)
  console.error('run the exploratory driver first: node explore.mjs <run-dir>')
  process.exit(2)
}

const obstacles = record.obstacles ?? []
if (obstacles.length === 0) {
  console.log('这次探索没有记录任何障碍。')
  process.exit(0)
}

if (wanted === null) {
  console.log(`# 探索记录里的 ${obstacles.length} 条障碍\n`)
  obstacles.forEach((obstacle, index) => {
    const guide = CATEGORY_GUIDE[obstacle.category] ?? { label: obstacle.category }
    const where = obstacle.step ? `（第 ${obstacle.step} 步）` : ''
    console.log(`${index + 1}. \`${obstacle.category}\` ${guide.label} — ${obstacle.text}${where}`)
  })
  console.log('\n用 --obstacle <n> 生成其中一条的 issue 起草。')
  process.exit(0)
}

const obstacle = obstacles[wanted - 1]
if (!obstacle) {
  console.error(`没有第 ${wanted} 条障碍；本次共 ${obstacles.length} 条。`)
  process.exit(2)
}

const guide = CATEGORY_GUIDE[obstacle.category] ?? {
  label: obstacle.category,
  titlePrefix: '',
  body: '',
}
const env = record.environment ?? {}
const step = obstacle.step ? (record.steps ?? [])[obstacle.step - 1] : null
const evidenceDir = path.join(path.resolve(runDir), 'evidence/explore')

console.log(`## 标题`)
console.log('')
console.log(`${guide.titlePrefix} ${obstacle.text}`.trim())
console.log('')
console.log('## 背景')
console.log('')
console.log(`探索性运行（非回归证据）在一次「第一次使用者」的走查里记录到一条障碍。`)
console.log('')
console.log(`- 类别：\`${obstacle.category}\`（${guide.label}）`)
console.log(`- 候选：\`${env.candidate ?? 'unknown'}\`${env.candidateDirty ? '（工作区有未提交改动）' : ''}`)
console.log(`- 窗口：${env.width ?? '?'}×${env.height ?? '?'}`)
console.log(`- 主题：${env.theme ?? '?'}`)
console.log(`- 减弱动效：${env.reducedMotion ? '开' : '关'}`)
console.log(`- 记录时间：${obstacle.at ?? 'unknown'}`)
console.log('')
console.log('## 现象')
console.log('')
console.log(guide.body)
console.log('')
console.log(obstacle.text)
console.log('')
console.log('## 最小复现')
console.log('')
if (step) {
  console.log(`1. 意图：${step.intent}`)
  for (const [index, action] of (step.actions ?? []).entries()) {
    console.log(`${index + 2}. 操作：\`${action}\``)
  }
  if (step.expect) console.log(`- 期望：${step.expect}`)
  if (step.actual) console.log(`- 实际：${step.actual}`)
} else {
  console.log('（这条障碍没有归属到某一步；看截图自己补一次路径）')
}
console.log('')
console.log('## 证据')
console.log('')
const shots = obstacle.shots ?? []
if (shots.length > 0) {
  for (const shot of shots) console.log(`- \`${path.join(evidenceDir, `${shot}.png`)}\``)
} else {
  console.log('- 这条障碍没有截图；先 `shot <name>` 再记一次。')
}
console.log(`- 完整探索记录：\`${machinePath}\``)
if (repo) console.log(`- 仓库：\`${repo}\``)
console.log('')
console.log('## 不做什么')
console.log('')
console.log('- 这不是回归证据：探索运行没有断言，不能作为「已验证」引用。')
console.log('- 修复后要在 `features/` 对应的功能地图上补一条可复跑的断言，而不是重跑探索。')
console.log('')
