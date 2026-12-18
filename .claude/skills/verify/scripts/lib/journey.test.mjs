/**
 * `journey.mjs` 里「设计内的拒绝」判据的机检测试（#684 / PR #689）。
 *
 * 被守住的规则只有一条：一条被记录的 API 响应只有在**五条同时成立**时才算
 * 「产品按契约拒绝」，其余一律记故障。五条是
 *   1. 本次运行确实是无模型模式（`llmEnabled === false`）；
 *   2. 响应与被测后端同源；
 *   3. 请求是旅程预期的那个（`GET /api/artifacts/explainers`、`checkModel=true`、
 *      `learningUnitId` / `studyThreadId` 恰好一个）；
 *   4. 状态恰好 503；
 *   5. 响应体 `detail.code` 恰好 `MODEL_NOT_CONFIGURED`。
 *
 * 最容易被放松的一条是第 5 条：`PROVIDER_UNAVAILABLE`、
 * `TRANSCRIPT_PERSIST_FAILED` 也是正式契约码，按「只要是契约码就放行」改一行
 * 就能让真实故障静默变成「设计内拒绝」。这里每一个反例都是那个方向的一个入口。
 *
 * 纯函数测试：不启动后端、不启动浏览器、不读进程环境，所以不需要 Playwright
 * 或任何依赖，`node --test` 直接跑。入口在
 * `scripts/verify-backend-flow.sh` 的浏览器阶段之前（判据只在那个阶段生效，
 * 所以它必须先自证）。
 *
 * 同一个文件还守着 #529 的两条：
 *   - `INCOMPLETE`（断言全过、截图/ARIA 快照有缺口）不得算成功。判据只有一份，
 *     写在 `scripts/verify-backend-flow.sh` 的 `check_browser_result` 里，这里
 *     用它的 `--check-result` 入口跑固定样本，不复制 jq 表达式。
 *   - `runSession` 的失败分支必须把已经收集到的全部缺口写进
 *     `browser-failure.json`，不能让它只剩一堆单独的 `*.capture-failure.json`。
 */

import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { describe, it } from 'node:test'
import { fileURLToPath } from 'node:url'

import { resolveChromiumExecutable } from './chromium.mjs'
import {
  MODEL_NOT_CONFIGURED_REFUSAL,
  classifyApiResponse,
  isRecordedApiStatus,
  llmEnabledFromEnv,
  runSession,
} from './journey.mjs'

/** 被测后端的地址；旅程里 `VITE_API_BASE_URL` 指向它。 */
const API_ORIGIN = 'http://127.0.0.1:3187'

/** 旅程真正发出的那条请求的查询串。 */
const REFUSAL_SEARCH = 'checkModel=true&learningUnitId=unit-1'

const refusalUrl = (search = REFUSAL_SEARCH) =>
  `${API_ORIGIN}/api/artifacts/explainers?${search}`

/** 后端 `ModelUnavailable` handler 的响应体形状。 */
const refusalBody = (code = MODEL_NOT_CONFIGURED_REFUSAL.code) =>
  JSON.stringify({
    detail: { code, message: 'no model is configured for this run' },
  })

/** 一条「五条全部成立」的输入；用例只覆盖其中一条。 */
const contractRefusal = (overrides = {}) => ({
  apiUrl: API_ORIGIN,
  llmEnabled: false,
  method: 'GET',
  url: refusalUrl(),
  status: 503,
  bodyText: refusalBody(),
  ...overrides,
})

/** 记了、但不是契约拒绝：形状必须与改动前完全一致（`failure` + url/status）。 */
function assertFailure(input, why) {
  const result = classifyApiResponse(input)
  assert.notEqual(
    result?.kind,
    'refusal',
    `${why}：不得被记成契约拒绝，实际 ${JSON.stringify(result)}`,
  )
  assert.deepEqual(
    result,
    { kind: 'failure', fact: { url: input.url, status: input.status } },
    `${why}：必须按真实故障记录`,
  )
}

describe('放行：五条同时成立的唯一请求', () => {
  it('无模型模式 + 同源 + checkModel=true + 恰好一个学习目标 + 503 MODEL_NOT_CONFIGURED', () => {
    const result = classifyApiResponse(contractRefusal())
    assert.equal(result?.kind, 'refusal')
    assert.deepEqual(result.fact, {
      url: refusalUrl(),
      status: 503,
      method: 'GET',
      code: 'MODEL_NOT_CONFIGURED',
    })
  })

  it('学习目标是 studyThreadId 时同样放行（恰好一个，不限哪一个）', () => {
    const result = classifyApiResponse(
      contractRefusal({ url: refusalUrl('checkModel=true&studyThreadId=thread-7') }),
    )
    assert.equal(result?.kind, 'refusal')
  })
})

describe('不放行：本次运行没说清是无模型模式', () => {
  // 只有从启动环境里读到明确的否定值才算无模型模式；「没写」不默认成立。
  for (const llmEnabled of [undefined, null, '1', 'true']) {
    it(`llmEnabled=${JSON.stringify(llmEnabled)} 时，同一条 503 仍是故障`, () => {
      assertFailure(
        contractRefusal({ llmEnabled }),
        `llmEnabled=${JSON.stringify(llmEnabled)}`,
      )
    })
  }
})

describe('不放行：状态码不是 503', () => {
  for (const status of [500, 502, 504, 404, 429]) {
    it(`status=${status} 时仍按故障记录（同路径、同查询、同契约码）`, () => {
      assertFailure(contractRefusal({ status }), `status=${status}`)
    })
  }
})

describe('不放行：契约码不是 MODEL_NOT_CONFIGURED', () => {
  // 这一组是本次要守的核心反例：按「契约码就放行」改，这些故障会被静默吞掉。
  for (const code of [
    'PROVIDER_UNAVAILABLE',
    'TRANSCRIPT_PERSIST_FAILED',
    'SOMETHING_ELSE',
    'model_not_configured',
  ]) {
    it(`detail.code=${code} 时仍是故障`, () => {
      assertFailure(
        contractRefusal({ bodyText: refusalBody(code) }),
        `detail.code=${code}`,
      )
    })
  }
})

describe('不放行：响应体读不到或读不懂', () => {
  it('bodyText=null 时仍是故障', () => {
    assertFailure(contractRefusal({ bodyText: null }), 'bodyText=null')
  })

  it('bodyText 是空串时仍是故障', () => {
    assertFailure(contractRefusal({ bodyText: '' }), 'bodyText=""')
  })

  it('bodyText 不是 JSON（如反向代理的错误页）时仍是故障', () => {
    assertFailure(
      contractRefusal({ bodyText: '<html><body>503 Service Unavailable</body></html>' }),
      'bodyText 不是 JSON',
    )
  })

  it('响应体没有 detail 时仍是故障', () => {
    assertFailure(
      contractRefusal({ bodyText: JSON.stringify({ code: 'MODEL_NOT_CONFIGURED' }) }),
      'code 在顶层 body.code',
    )
  })

  it('契约码在顶层 body.code 而不是 detail.code 时仍是故障', () => {
    assertFailure(
      contractRefusal({
        bodyText: JSON.stringify({
          code: 'MODEL_NOT_CONFIGURED',
          detail: 'no model configured',
        }),
      }),
      'detail 是字符串、code 在顶层',
    )
  })
})

describe('不放行：请求不是旅程预期的那个', () => {
  it('路由换成 /api/agent/runs 时仍是故障', () => {
    assertFailure(
      contractRefusal({
        url: `${API_ORIGIN}/api/agent/runs?${REFUSAL_SEARCH}`,
      }),
      '路由不同',
    )
  })

  it('缺少 checkModel 时仍是故障', () => {
    assertFailure(
      contractRefusal({ url: refusalUrl('learningUnitId=unit-1') }),
      'checkModel 缺失',
    )
  })

  for (const flag of ['false', '1', 'TRUE', '']) {
    it(`checkModel=${JSON.stringify(flag)} 时仍是故障`, () => {
      assertFailure(
        contractRefusal({
          url: refusalUrl(`checkModel=${flag}&learningUnitId=unit-1`),
        }),
        `checkModel=${JSON.stringify(flag)}`,
      )
    })
  }

  it('方法换成 POST 时仍是故障', () => {
    assertFailure(contractRefusal({ method: 'POST' }), 'method=POST')
  })
})

describe('不放行：学习目标不是恰好一个', () => {
  it('learningUnitId 与 studyThreadId 同时给时仍是故障', () => {
    assertFailure(
      contractRefusal({
        url: refusalUrl('checkModel=true&learningUnitId=unit-1&studyThreadId=thread-7'),
      }),
      '两个目标同时给',
    )
  })

  it('两个目标都不给时仍是故障', () => {
    assertFailure(
      contractRefusal({ url: refusalUrl('checkModel=true') }),
      '一个目标都没有',
    )
  })

  it('目标给了但值是空串时仍是故障', () => {
    assertFailure(
      contractRefusal({ url: refusalUrl('checkModel=true&learningUnitId=') }),
      'learningUnitId 为空',
    )
  })
})

describe('不放行：响应与被测后端不同源', () => {
  it('只把 origin 换成别的端口，其余完全相同，仍是故障', () => {
    assertFailure(
      contractRefusal({
        url: `http://127.0.0.1:9999/api/artifacts/explainers?${REFUSAL_SEARCH}`,
      }),
      'origin 不同（不同端口）',
    )
  })

  it('origin 换成另一个主机名，仍是故障', () => {
    assertFailure(
      contractRefusal({
        url: `http://localhost:3187/api/artifacts/explainers?${REFUSAL_SEARCH}`,
      }),
      'origin 不同（主机名不同）',
    )
  })

  it('url 不是合法 URL 时仍是故障', () => {
    assertFailure(contractRefusal({ url: '/api/artifacts/explainers?checkModel=true&learningUnitId=unit-1' }), 'url 无 origin')
  })

  it('apiUrl 自己也读不出来时仍是故障', () => {
    assertFailure(contractRefusal({ apiUrl: 'not a url' }), 'apiUrl 非法')
  })
})

describe('2xx/3xx 不记，其余一律记', () => {
  for (const status of [200, 201, 204, 304]) {
    it(`status=${status} 不记录（classifyApiResponse 返回 null）`, () => {
      const result = classifyApiResponse(contractRefusal({ status }))
      assert.equal(result, null)
      assert.equal(isRecordedApiStatus(status), false)
    })
  }
})

describe('llmEnabledFromEnv：只有明确的否定值才是 false', () => {
  for (const raw of ['0', 'false', 'off', 'no', ' OFF ', 'False']) {
    it(`${JSON.stringify(raw)} -> false`, () => {
      assert.equal(llmEnabledFromEnv(raw), false)
    })
  }

  for (const raw of ['1', 'true', 'yes', 'ON']) {
    it(`${JSON.stringify(raw)} -> true`, () => {
      assert.equal(llmEnabledFromEnv(raw), true)
    })
  }

  for (const raw of [undefined, null, '', '   ']) {
    it(`${JSON.stringify(raw)} -> null（没说，不放行）`, () => {
      assert.equal(llmEnabledFromEnv(raw), null)
    })
  }
})

describe('isRecordedApiStatus', () => {
  for (const status of [200, 204, 301, 302, 399]) {
    it(`${status} -> false（不记）`, () => {
      assert.equal(isRecordedApiStatus(status), false)
    })
  }

  for (const status of [400, 404, 429, 500, 503, 504, 0, undefined, null]) {
    it(`${JSON.stringify(status)} -> true（记）`, () => {
      assert.equal(isRecordedApiStatus(status), true)
    })
  }
})

// --- W4：「现在」必须走命令面板条目，而且「开始」要回到同一条线程 ---
//
// 这一步的全部价值在两件事上：入口是用户能点的真实控件（命令面板里的 `nav-coach-now`，
// 不是深链），以及计划里的「开始」回到刚才那条线程（不是新建、不是列表）。两件事都只在
// 整条浏览器旅程里跑得到，所以这里是源码级守卫：它不证明行为，但它会在有人把这一步改成
// `goto('/coach/now')`、或让「开始」不再核对线程 id 时变红——那种改动看起来仍然通过，
// 实际什么都没证明。
const JOURNEY_SOURCE = readFileSync(
  path.join(path.dirname(fileURLToPath(import.meta.url)), 'journey.mjs'),
  'utf8',
)

describe('「现在」的驱动步骤不能被改回深链或去掉同线程断言', () => {
  // 断言写成空白宽容的正则：这几处如果被格式化拆成多行，字符串匹配会假红。
  it('从命令面板的快速跳转按钮打开面板，再点那个真实条目', () => {
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.label\(\s*'快速跳转'\s*\)/,
      '必须通过顶栏 `aria-label="快速跳转"` 的按钮打开命令面板',
    )
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.role\(\s*'option',\s*'一次坐下的 30 分钟计划',\s*\{\s*match:\s*'substring'\s*\}\s*\)/,
      '必须点命令面板里 `nav-coach-now` 那个条目（按可访问名定位，不按 id 或列表下标）',
    )
  })

  it('不直接导航到 /coach/now', () => {
    assert.doesNotMatch(
      JOURNEY_SOURCE,
      /goto\([^)]*coach\/now/,
      '「现在」只能从命令面板进入；深链会绕开用户真正走的那条路',
    )
  })

  it('点的是计划里的「开始」，并等回到同一个 threadId', () => {
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.inside\(\s*'\[data-testid="coach-now-action-continue-thread"\]',\s*'link',\s*`开始：继续「\$\{title\}」`,?\s*\)/,
      '点「开始」必须限定在「继续线程」那条动作里，并按它自己的 aria-label（`开始：继续「<标题>」`）定位',
    )
    // 页面上每条计划链接的可见文字都是「开始」：按 `'开始'` 定位会落到第一条，
    // 也就是到期复查那条。这条守卫拦住那种退回去的写法。
    assert.doesNotMatch(
      JOURNEY_SOURCE,
      /TARGET\.inside\(\s*'\[data-testid="coach-now-action-continue-thread"\]',\s*'link',\s*'开始'\s*\)/,
      '不能只按全页重名的「开始」定位：必须带动作标题',
    )
    assert.match(
      JOURNEY_SOURCE,
      /waitForUrl\(\s*new RegExp\(`\/threads\/\$\{threadId\}\$`\)/,
      '「开始」之后必须断言回到同一个 threadId',
    )
  })
})

// --- #941：任务调整入口与下一步约定保存定稿 -------------------------------
//
// 界面顶栏的入口按钮现在是「调整任务」（窄栏只显示图标，可访问名仍来自
// `aria-label`），表单字段是「下一步约定」（`#meta-next`），提交按钮是「保存目标」。
// 旧脚本仍在 `[data-testid="thread-task-overview"]` 里找「修改目标」，页面早已没有
// 这个控件，旅程会一路等到动作超时。下面把这条路径的定位方式与保存后核对钉住。
describe('#941 任务调整入口按可访问名定位并核对保存结果', () => {
  it('按顶栏可访问名「调整任务」打开，不按旧文案「修改目标」查找', () => {
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.role\(\s*'button',\s*'调整任务'\s*\)/,
      '必须用顶栏按钮的可访问名「调整任务」打开任务调整表单（窄栏只显示图标时也只有它稳定）',
    )
    assert.doesNotMatch(
      JOURNEY_SOURCE,
      /修改目标/,
      '界面已无「修改目标」；按旧文案定位会让旅程等不到元素而超时',
    )
  })

  it('入口按钮不在 [data-testid="thread-task-overview"] 内查找', () => {
    assert.doesNotMatch(
      JOURNEY_SOURCE,
      /TARGET\.inside\(\s*'\[data-testid="thread-task-overview"\]'\s*,\s*'button'/,
      '顶栏开关由 topbarToolbar 渲染（可能经 portal 进 TopNavSlot），不在 thread-task-overview 里',
    )
  })

  it('展开后断言收起态可访问名、下一步约定字段与提交按钮', () => {
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.role\(\s*'button',\s*'收起任务调整'\s*\)/,
      '点开后按钮可访问名切换为「收起任务调整」，用它证明表单确实展开了',
    )
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.css\(\s*'#meta-next'\s*\)/,
      '「下一步约定」输入框是 #meta-next（与 label htmlFor 一致），填的是待保存文本',
    )
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.role\(\s*'button',\s*'保存目标'\s*\)/,
      '提交按钮按可访问名「保存目标」定位',
    )
  })

  it('保存后断言表单关闭（回到「调整任务」）并从公开 bundle 核对 nextAction', () => {
    assert.match(
      JOURNEY_SOURCE,
      /assertValue\(\s*TARGET\.css\(\s*'#meta-next'\s*\),\s*nextAction\s*\)/,
      '提交前要确认输入框里确实是待保存的下一步约定',
    )
    assert.match(
      JOURNEY_SOURCE,
      /TARGET\.role\(\s*'button',\s*'保存目标'\s*\)[\s\S]*?assertVisible\(\s*TARGET\.role\(\s*'button',\s*'调整任务'\s*\)/,
      '保存成功后表单关闭、按钮可访问名回到「调整任务」，必须显式断言这一保存反馈',
    )
    assert.match(
      JOURNEY_SOURCE,
      /assertCount\(\s*TARGET\.css\(\s*'#meta-next'\s*\),\s*0/,
      '保存成功会关闭表单：输入框必须消失，仅断言页面出现文本不足以证明已保存',
    )
    assert.match(
      JOURNEY_SOURCE,
      /afterNextAction\?\.thread\?\.nextAction\s*\?\?\s*null,\s*nextAction/,
      '必须从公开 bundle 复核 nextAction，而不是只信页面文本',
    )
  })
})

// --- #529：INCOMPLETE 不是成功 -------------------------------------------
//
// 判据本身只写在 `scripts/verify-backend-flow.sh` 的 `check_browser_result`
// 里。这里不复制表达式：`--check-result` 是那条判据自己的入口，测试通过它跑
// 固定的 `browser-result*.json` 样本。复制一份判据会让两边一起漂移，而这张
// 测试要守的正是「INCOMPLETE 不得打印 PASS」这件事本身。
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../../..')
const FLOW_SCRIPT = path.join(REPO_ROOT, 'scripts', 'verify-backend-flow.sh')

/** 临时目录在进程退出时统一删掉，用例之间不共享状态。 */
const tempDirs = []
process.on('exit', () => {
  for (const dir of tempDirs) rmSync(dir, { recursive: true, force: true })
})

/** 一次 `--check-result` 调用；样本与报告都落在临时目录里。 */
function checkBrowserResult(phase, body, extraFiles = {}) {
  const dir = mkdtempSync(path.join(tmpdir(), 'journey-result-'))
  tempDirs.push(dir)
  for (const [name, content] of Object.entries(extraFiles)) {
    writeFileSync(path.join(dir, name), `${JSON.stringify(content, null, 2)}\n`)
  }
  const file = path.join(dir, 'browser-result.json')
  writeFileSync(file, `${JSON.stringify(body, null, 2)}\n`)
  const run = spawnSync('bash', [FLOW_SCRIPT, '--check-result', phase, file], { encoding: 'utf8' })
  return {
    dir,
    file,
    status: run.status,
    stdout: run.stdout,
    stderr: run.stderr,
    report: () => readFileSync(path.join(dir, `browser-result-check-${phase}.txt`), 'utf8'),
  }
}

/** 一条断言全过、证据完整的 primary 结果。 */
const primaryResult = (overrides = {}) => ({
  result: 'PASS',
  phase: 'primary',
  driver: 'ego',
  unitId: 'unit-1',
  threadId: 'thread-1',
  noteId: 'note-1',
  noteRevision: 2,
  second: { unitId: 'unit-2', threadId: 'thread-2', noteId: 'note-2', noteRevision: 2 },
  recall: { attemptId: 'answer-1', snapshotId: 'snapshot-1', rawAnswer: 'answer' },
  draftRestored: true,
  explicitStart: true,
  readingCreatesNoThread: true,
  startIdempotent: true,
  coachNowPlanRead: true,
  coachNowStartReturnsThread: true,
  assertions: { passed: 40, failed: 0, skipped: 0 },
  evidenceGaps: [],
  ...overrides,
})

/** 一条断言全过、证据完整的 restart 结果。 */
const restartResult = (overrides = {}) =>
  primaryResult({ phase: 'restart', threadListUnchanged: true, startStillIdempotent: true, repeatAttemptId: 'answer-2', ...overrides })

describe('浏览器验收不能凭 PASS 字段放行', () => {
  it('重试不得复用原作答 ID', () => {
    assert.equal(checkBrowserResult('restart', restartResult({ repeatAttemptId: 'answer-1' })).status, 1)
  })
  for (const flag of ['explicitStart', 'readingCreatesNoThread', 'startIdempotent', 'coachNowPlanRead', 'coachNowStartReturnsThread']) {
    it(`primary 缺少 ${flag} 时拒绝`, () => {
      assert.equal(checkBrowserResult('primary', primaryResult({ [flag]: undefined })).status, 1)
    })
  }
  for (const [phase, make] of [['primary', primaryResult], ['restart', restartResult]]) {
    for (const key of ['unitId', 'threadId', 'noteId']) {
      it(`${phase} 两章共用 ${key} 时拒绝`, () => {
        const result = make()
        result.second[key] = result[key]
        assert.equal(checkBrowserResult(phase, result).status, 1)
      })
    }
    for (const [reason, patch] of [
      ['缺少第二章', { second: undefined }],
      ['缺失回忆记录', { recall: undefined }],
      ['缺失冻结快照', { recall: { attemptId: 'answer-1', rawAnswer: 'answer' } }],
      ['缺失原始答案', { recall: { attemptId: 'answer-1', snapshotId: 'snapshot-1' } }],
      ['阶段不符', { phase: 'other' }],
      ['跳过断言', { assertions: { passed: 10, failed: 0, skipped: 1 } }],
      ['断言失败', { assertions: { passed: 10, failed: 1, skipped: 0 } }],
      ['没有执行断言', { assertions: { passed: 0, failed: 0, skipped: 0 } }],
      ['证据有缺口', { evidenceGaps: [{ artifact: 'missing' }] }],
    ]) {
      it(`${phase} ${reason}时拒绝`, () => {
        assert.equal(checkBrowserResult(phase, make(patch)).status, 1)
      })
    }
  }
})

const gap = (artifact, stage, status, message) => ({
  artifact,
  stage,
  status,
  message,
  url: 'http://127.0.0.1:4173/analysis/doc-1',
})

describe('#529 PASS 仍然通过（判据没有把成功也掐掉）', () => {
  it('primary：断言全过且无缺口 -> exit 0，打印 PASS', () => {
    const run = checkBrowserResult('primary', primaryResult())
    assert.equal(run.status, 0, run.stderr)
    assert.match(run.stdout, /PASS: browser result \(primary\)/)
  })

  it('restart：三个标志齐全且无缺口 -> exit 0', () => {
    const run = checkBrowserResult('restart', restartResult())
    assert.equal(run.status, 0, run.stderr)
    assert.match(run.stdout, /PASS: browser result \(restart\)/)
  })
})

describe('#529 INCOMPLETE 不得算成功', () => {
  const incompletePrimary = () =>
    primaryResult({
      result: 'INCOMPLETE',
      evidenceGaps: [
        gap('02-material-unorganized', 'screenshot', 'FAIL', 'Page.captureScreenshot did not answer within 30000ms'),
        gap('03-teaching-organized', 'screenshot', 'NOT RUN', 'Page.captureScreenshot already timed out at 02-material-unorganized'),
      ],
    })

  it('primary 的 INCOMPLETE exit 非 0，并且从不打印 PASS', () => {
    const run = checkBrowserResult('primary', incompletePrimary(), {
      '02-material-unorganized.screenshot.capture-failure.json': gap(
        '02-material-unorganized',
        'screenshot',
        'FAIL',
        'Page.captureScreenshot did not answer within 30000ms',
      ),
    })
    assert.notEqual(run.status, 0, `INCOMPLETE 必须是失败，实际 exit ${run.status}\n${run.stdout}`)
    assert.doesNotMatch(run.stdout, /PASS:/, 'INCOMPLETE 不得打印任何 PASS 行')
  })

  it('失败信息写明这是证据不完整、不是断言失败，并给出缺口条数与位置', () => {
    const run = checkBrowserResult('primary', incompletePrimary())
    assert.match(run.stderr, /evidence is INCOMPLETE \(primary\), not an assertion failure/)
    assert.match(run.stderr, /the assertions above passed/)
    assert.match(run.stderr, /evidence gaps: 2/, '缺口条数必须出现')
    assert.match(run.stderr, /02-material-unorganized screenshot FAIL/, '每条缺口都要列出')
    assert.match(run.stderr, /03-teaching-organized screenshot NOT RUN/)
    assert.match(run.stderr, /browser-result-check-primary\.txt/, '要能顺手找到完整报告')
  })

  it('断言真失败时报告第一步（断言未过），不与「证据不完整」混为一谈', () => {
    const run = checkBrowserResult(
      'primary',
      primaryResult({
        result: 'FAIL',
        evidenceGaps: [gap('02-material-unorganized', 'screenshot', 'FAIL', 'boom')],
      }),
    )
    assert.notEqual(run.status, 0)
    assert.match(run.stderr, /browser assertions did not complete \(primary\)/)
    assert.doesNotMatch(run.stderr, /evidence is INCOMPLETE/, '断言失败不得被描述成证据不完整')
    assert.match(run.stderr, /actual: result=FAIL/)
  })

  it('PASS 但行为标志不成立仍然被拒（判据没有被放宽）', () => {
    const run = checkBrowserResult('primary', primaryResult({ draftRestored: false }))
    assert.notEqual(run.status, 0)
    assert.match(run.stderr, /browser assertions did not complete/)
  })

  it('restart 的 INCOMPLETE 也被拒：第二处 jq 断言没有漏掉', () => {
    const run = checkBrowserResult(
      'restart',
      restartResult({
        result: 'INCOMPLETE',
        evidenceGaps: [gap('12-draft-restored-after-restart', 'aria-snapshot', 'FAIL', 'snapshot failed')],
      }),
    )
    assert.notEqual(run.status, 0, `restart 的 INCOMPLETE 必须是失败，实际 exit ${run.status}\n${run.stdout}`)
    assert.doesNotMatch(run.stdout, /PASS:/)
    assert.match(run.stderr, /evidence is INCOMPLETE \(restart\)/)
    assert.match(run.stderr, /evidence gaps: 1/)
  })

  it('restart 缺 threadListUnchanged 被拒', () => {
    const body = restartResult()
    delete body.threadListUnchanged
    const run = checkBrowserResult('restart', body)
    assert.notEqual(run.status, 0)
    assert.match(run.stderr, /browser assertions did not complete/)
  })

  it('缺口清单与断言结果落在证据目录的检查报告里', () => {
    const run = checkBrowserResult('primary', incompletePrimary(), {
      '02-material-unorganized.screenshot.capture-failure.json': gap(
        '02-material-unorganized',
        'screenshot',
        'FAIL',
        'Page.captureScreenshot did not answer within 30000ms',
      ),
    })
    const report = run.report()
    assert.match(report, /evidence gaps: 2/)
    assert.match(report, /assertions that ran: \{"passed":40,"failed":0,"skipped":0\}/)
    assert.match(report, /02-material-unorganized screenshot FAIL/)
    assert.match(report, /02-material-unorganized\.screenshot\.capture-failure\.json/, '缺口文件要按文件名列出')
    assert.match(run.stderr, /02-material-unorganized\.screenshot\.capture-failure\.json/, 'stderr 也要给出缺口文件')
  })

  it('未知阶段是用法错误，不是通过', () => {
    const run = checkBrowserResult('nonsense', primaryResult())
    assert.notEqual(run.status, 0)
    assert.match(run.stderr, /USAGE:/)
  })
})

// --- #529：失败也要留住已经收集到的缺口 -----------------------------------
//
// `runSession` 的 catch 分支以前只写 `evidenceFailure` 与断言数：一次 FAIL
// 之后，此前记下的全部缺口只剩一堆单独的 `*.capture-failure.json`。
// 下面用假驱动注入缺口，再让旅程在第一步就抛错，正好落在那个分支。
async function runFailingSession(gaps, failure) {
  const written = new Map()
  const calls = { proofs: [], closed: 0 }
  const driver = {
    driverName: 'fake',
    phase: 'primary',
    config: {
      uiUrl: 'http://127.0.0.1:4173',
      apiUrl: 'http://127.0.0.1:3187',
      expectedVersion: '0.0.0-test',
      samplePath: '/tmp/sample.md',
    },
    stats: { passed: 7, failed: 1, skipped: 0 },
    pageErrors: [],
    consoleErrors: [],
    apiFailures: [],
    contractRefusals: [],
    evidenceGaps: () => [...gaps],
    async beginSession() {},
    async goto() {},
    async assertVisible() {
      throw failure
    },
    async action() {},
    async proof(name) {
      calls.proofs.push(name)
    },
    async writeEvidence(name, content) {
      written.set(name, content)
    },
    async readEvidence(name) {
      return written.get(name) ?? ''
    },
    async drainEvents() {},
    async close() {
      calls.closed += 1
    },
  }
  const logs = []
  const originalLog = console.log
  console.log = (...args) => logs.push(args.join(' '))
  try {
    await assert.rejects(
      () => runSession(driver),
      (error) => error === failure,
      'runSession 必须把失败抛出去，不能吞掉',
    )
  } finally {
    console.log = originalLog
  }
  const failureBody = written.has('browser-failure.json')
    ? JSON.parse(written.get('browser-failure.json'))
    : null
  const summaries = logs
    .filter((line) => line.startsWith('{'))
    .map((line) => JSON.parse(line))
  return { written, calls, logs, failure: failureBody, summaries }
}

describe('#529 失败证据保留累计缺口', () => {
  const accumulated = [
    gap('02-material-unorganized', 'screenshot', 'FAIL', 'Page.captureScreenshot did not answer within 30000ms'),
    gap('03-teaching-organized', 'screenshot', 'NOT RUN', 'Page.captureScreenshot already timed out at 02-material-unorganized'),
    gap('04-reading-no-thread', 'aria-snapshot', 'FAIL', 'snapshot: element detached'),
  ]

  it('断言失败时 browser-failure.json 带着全部累计缺口', async () => {
    const { failure } = await runFailingSession(accumulated, new Error('找不到「资料库」标题'))
    assert.ok(failure, 'browser-failure.json 必须写出来')
    assert.equal(failure.result, 'FAIL')
    assert.equal(failure.failureKind, 'assertion')
    assert.equal(failure.error, '找不到「资料库」标题')
    assert.deepEqual(failure.evidenceGaps, accumulated, '已收集的缺口必须全部留下，不是一条')
    assert.deepEqual(failure.assertions, { passed: 7, failed: 1, skipped: 0 })
  })

  it('console 汇总里带缺口条数', async () => {
    const { summaries } = await runFailingSession(accumulated, new Error('找不到「资料库」标题'))
    const failed = summaries.find((row) => row.result === 'FAIL')
    assert.ok(failed, `没有找到 FAIL 汇总行：${JSON.stringify(summaries)}`)
    assert.equal(failed.evidenceGaps, 3)
  })

  it('evidence-capture 失败同样保留缺口（两个失败类别都不丢）', async () => {
    const evidenceFailure = gap('07-draft-saved', 'screenshot', 'FAIL', 'Page.captureScreenshot timeout')
    const error = Object.assign(new Error('证据捕获失败 07-draft-saved（screenshot）'), { evidenceFailure })
    const { failure } = await runFailingSession([evidenceFailure], error)
    assert.equal(failure.failureKind, 'evidence-capture')
    assert.deepEqual(failure.evidenceFailure, evidenceFailure)
    assert.deepEqual(failure.evidenceGaps, [evidenceFailure])
  })

  it('没有缺口时也写 evidenceGaps: []，下游可以无条件读', async () => {
    const { failure } = await runFailingSession([], new Error('找不到「资料库」标题'))
    assert.deepEqual(failure.evidenceGaps, [])
  })

  it('失败前已经写下的缺口文件本身不被覆盖（只读它们，不重写）', async () => {
    const { written, calls } = await runFailingSession(accumulated, new Error('boom'))
    assert.deepEqual(calls.proofs, ['99-failure'], '失败时补一次失败现场截图')
    assert.equal(calls.closed, 1, 'finally 里必须关掉浏览器')
    assert.ok(written.has('browser-console.json'))
    assert.ok(!written.has('02-material-unorganized.screenshot.capture-failure.json'), '缺口文件由 proof() 写，runSession 不重写')
  })
})

// --- locally installed Chromium resolution --------------------------------

it('resolveChromiumExecutable prefers CHROMIUM_BIN without probing PATH', () => {
  const calls = []
  const result = resolveChromiumExecutable({
    env: { CHROMIUM_BIN: '/custom/chrome', PATH: '/usr/bin', HOME: '/home/x' },
    exists: (candidate) => {
      calls.push(candidate)
      return false
    },
    readdir: () => [],
  })
  assert.equal(result, '/custom/chrome')
  assert.deepEqual(calls, [])
})

it('resolveChromiumExecutable finds a PATH browser or the Playwright headless shell', () => {
  const fromPath = resolveChromiumExecutable({
    env: { PATH: '/usr/bin:/bin', HOME: '/home/x' },
    exists: (candidate) => candidate === '/usr/bin/google-chrome-stable',
    readdir: () => [],
  })
  assert.equal(fromPath, '/usr/bin/google-chrome-stable')

  const cache = '/home/x/.cache/ms-playwright'
  const headless = `${cache}/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell`
  const fromCache = resolveChromiumExecutable({
    env: { PATH: '/usr/bin', HOME: '/home/x' },
    exists: (candidate) => candidate === cache || candidate === headless,
    readdir: () => ['chromium_headless_shell-1248'],
  })
  assert.equal(fromCache, headless)

  const missing = resolveChromiumExecutable({
    env: { PATH: '', HOME: '/home/x' },
    exists: () => false,
    readdir: () => [],
  })
  assert.equal(missing, null)
})
