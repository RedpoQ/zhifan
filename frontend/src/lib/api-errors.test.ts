import { describe, expect, it } from 'vitest'

import { AGENT_ERROR_CODES } from './api-errors'

/**
 * The backend's frozen `_ERROR_STATUS` table, copied here **on purpose** (same
 * order, `backend/app/api/agent.py`). The frontend must not read backend source
 * at runtime, so this test is the machine signal that the two tables are the
 * same: adding a code on either side makes it red. If you are adding a code,
 * change `api-errors.ts` first and then this list — never let them drift.
 */
const BACKEND_ERROR_CODES = [
  'RESOURCE_NOT_FOUND',
  'SOURCE_UNAVAILABLE',
  'REVISION_CONFLICT',
  'STALE_CONTEXT',
  'AUTHORIZATION_REQUIRED',
  'AUTH_INVALID',
  'MODEL_NOT_ENTITLED',
  'MODEL_NOT_CONFIGURED',
  'PROVIDER_UNAVAILABLE',
  'MODEL_CAPABILITY_UNSUPPORTED',
  'tool_not_allowed',
  'IDEMPOTENCY_CONFLICT',
  'RUN_INTERRUPTED',
  'RUN_CANCELLED',
  'MIGRATION_REQUIRED',
  'MIGRATION_FAILED',
  'TRANSCRIPT_PERSIST_FAILED',
  'CONVERSATION_BUSY',
  'EMPTY_RESPONSE',
  'MODEL_CONCURRENCY_LIMIT',
] as const

describe('AGENT_ERROR_CODES', () => {
  it('matches the backend frozen error-code table exactly', () => {
    expect(new Set(AGENT_ERROR_CODES)).toEqual(new Set(BACKEND_ERROR_CODES))
  })
})
