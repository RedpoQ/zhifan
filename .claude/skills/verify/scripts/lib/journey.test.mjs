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
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  MODEL_NOT_CONFIGURED_REFUSAL,
  classifyApiResponse,
  isRecordedApiStatus,
  llmEnabledFromEnv,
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
