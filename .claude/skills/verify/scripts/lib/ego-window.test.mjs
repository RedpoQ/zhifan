/**
 * ego 窗口前置检查的机检测试（#528）。
 *
 * 守的是这两条：没有可见窗口时要在秒级拦住并说清怎么修；探测不可用时**不能**
 * 把一次本来能跑的运行判死。文案也是契约的一部分——#528 之前花了 14 次 15s 超时
 * 才看出是窗口问题，所以「拦下来时说了什么」不许退化成一句泛泛的错误。
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  ALLOW_HIDDEN_VALUES,
  EGO_WINDOW_QUERY,
  allowHiddenFromEnv,
  egoWindowVerdict,
  parseWindowedEgoProcess,
  probeEgoWindow,
} from './ego-window.mjs'

const WINDOWED = { pid: 23228, process: 'ego', title: 'New Tab - ego' }

describe('#528 解析 Get-Process 输出', () => {
  it('有一条带窗口的进程时认出 pid 与标题', () => {
    assert.deepEqual(
      parseWindowedEgoProcess('{"Id":23228,"ProcessName":"ego","MainWindowTitle":"New Tab - ego"}'),
      WINDOWED,
    )
  })

  it('输出是数组时取第一条', () => {
    assert.deepEqual(
      parseWindowedEgoProcess('[{"Id":7,"ProcessName":"ego","MainWindowTitle":"A"},{"Id":8,"ProcessName":"ego"}]'),
      { pid: 7, process: 'ego', title: 'A' },
    )
  })

  it('没有带窗口的进程（空输出）是 null，不是「有窗口」', () => {
    assert.equal(parseWindowedEgoProcess(''), null)
    assert.equal(parseWindowedEgoProcess('   \n'), null)
    assert.equal(parseWindowedEgoProcess(null), null)
  })

  it('顶层是 null（Select-Object 没结果）也是 null', () => {
    assert.equal(parseWindowedEgoProcess('null'), null)
  })

  it('不是 JSON 或不带 Id 时是 null，不抛错', () => {
    assert.equal(parseWindowedEgoProcess('Failed to connect to ego_cli bootstrap'), null)
    assert.equal(parseWindowedEgoProcess('{"ProcessName":"ego"}'), null)
    assert.equal(parseWindowedEgoProcess('{"Id":0,"ProcessName":"ego"}'), null)
  })
})

describe('#528 有可见窗口时放行', () => {
  it('windowed 非空 -> ok，并且说明是哪个 pid', () => {
    const verdict = egoWindowVerdict({ probe: { known: true, windowed: WINDOWED } })
    assert.equal(verdict.ok, true)
    assert.equal(verdict.known, true)
    assert.match(verdict.note, /23228/)
    assert.match(verdict.note, /New Tab - ego/)
  })
})

describe('#528 没有可见窗口时拦住，并说清怎么修', () => {
  const verdict = egoWindowVerdict({ probe: { known: true, windowed: null } })

  it('ok=false，且是「已知」而不是「探测不到」', () => {
    assert.equal(verdict.ok, false)
    assert.equal(verdict.known, true)
  })

  it('消息写明 MainWindowHandle = 0、截图会超时、PNG 0 个，不是应用坏了', () => {
    assert.match(verdict.reason, /MainWindowHandle = 0/)
    assert.match(verdict.reason, /captureScreenshot/)
    assert.match(verdict.reason, /PNG 0 个/)
    assert.match(verdict.reason, /看起来就像应用坏了/)
  })

  it('消息给出可执行的修法：把窗口保持可见，而不是只说「失败」', () => {
    assert.match(verdict.reason, /把 ego lite 打开/)
    assert.match(verdict.reason, /窗口保持可见/)
    assert.match(verdict.reason, /最小化也不行/)
  })

  it('消息带跳过硬检查的出口，出口名和实现里的变量一致', () => {
    assert.match(verdict.reason, /VERIFY_EGO_ALLOW_HIDDEN=1/)
  })

  it('拦下时以 BLOCKED 开头，报告里不会被读成断言失败', () => {
    assert.match(verdict.reason, /^BLOCKED:/)
  })
})

describe('#528 探测不到时不得判死', () => {
  it('known=false -> ok=true，并且说明是未知', () => {
    const verdict = egoWindowVerdict({ probe: { known: false, windowed: null } })
    assert.equal(verdict.ok, true)
    assert.equal(verdict.known, false)
    assert.match(verdict.note, /未知/)
  })

  it('probe 整个缺失也当作未知，不抛错', () => {
    assert.equal(egoWindowVerdict({}).ok, true)
    assert.equal(egoWindowVerdict().ok, true)
  })
})

describe('#528 VERIFY_EGO_ALLOW_HIDDEN 出口', () => {
  it('设了出口：无窗口也放行，但留下「截图很可能全超时」的注记', () => {
    const verdict = egoWindowVerdict({ probe: { known: true, windowed: null }, allowHidden: true })
    assert.equal(verdict.ok, true)
    assert.equal(verdict.allowedByOverride, true)
    assert.match(verdict.note, /VERIFY_EGO_ALLOW_HIDDEN/)
    assert.match(verdict.note, /超时/)
  })

  it('出口只在有窗口判定失败时才相关；有窗口时放行不给 allowedByOverride', () => {
    const verdict = egoWindowVerdict({ probe: { known: true, windowed: WINDOWED }, allowHidden: true })
    assert.equal(verdict.ok, true)
    assert.equal(verdict.allowedByOverride, undefined)
  })

  it('解析只认白名单里的真值，其余（含空串）都是 false', () => {
    for (const raw of ALLOW_HIDDEN_VALUES) assert.equal(allowHiddenFromEnv(raw), true, raw)
    assert.equal(allowHiddenFromEnv(' ON '), true)
    for (const raw of ['', '  ', '0', 'false', 'no', 'off', undefined, null]) {
      assert.equal(allowHiddenFromEnv(raw), false, String(raw))
    }
  })
})

describe('#528 查询语句与探测实现', () => {
  it('查询只要带窗口的进程，并且只取一条', () => {
    assert.match(EGO_WINDOW_QUERY, /MainWindowHandle -ne 0/)
    assert.match(EGO_WINDOW_QUERY, /ProcessName -like 'ego\*'/)
    assert.match(EGO_WINDOW_QUERY, /Select-Object -First 1/)
  })

  it('探测能把「命令失败」和「没有窗口」分开', async () => {
    const failed = await probeEgoWindow({
      execFile: (bin, argv, opts, done) => done(new Error('pwsh missing'), '', ''),
    })
    assert.deepEqual(failed, { known: false, windowed: null })

    const ok = await probeEgoWindow({
      execFile: (bin, argv, opts, done) =>
        done(null, '{"Id":99,"ProcessName":"ego","MainWindowTitle":"T"}', ''),
    })
    assert.deepEqual(ok, { known: true, windowed: { pid: 99, process: 'ego', title: 'T' } })
  })

  it('探测没有结果输出（没有带窗口的进程）时是 known 但没有 windowed', async () => {
    const empty = await probeEgoWindow({ execFile: (bin, argv, opts, done) => done(null, '', '') })
    assert.deepEqual(empty, { known: true, windowed: null })
    assert.equal(egoWindowVerdict({ probe: empty }).ok, false)
  })
})
