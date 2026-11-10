import { afterEach, expect, it, vi } from 'vitest'
import { submitAnswer } from './api'

afterEach(() => vi.unstubAllGlobals())

it('sends an explicit skip action and returns persisted metadata', async () => {
  const response = { observation: { observationKind: 'skip', scorerRan: false, performanceResult: null } }
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(response)))
  vi.stubGlobal('fetch', fetch)
  expect(await submitAnswer('question-1', '', undefined, 'skip')).toEqual(response)
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ answer: '', action: 'skip' })
})

it('preserves the ordinary text payload without keyword classification', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response('{}'))
  vi.stubGlobal('fetch', fetch)
  await submitAnswer('question-1', '我不会', { text: '我不会' })
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ answer: '我不会', answerPayload: { text: '我不会' } })
})

it('sends the session idempotency key with the answer body', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response('{}'))
  vi.stubGlobal('fetch', fetch)
  await submitAnswer('question-1', '我不会', { text: '我不会' }, undefined, 'answer-key-1')
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    answer: '我不会',
    answerPayload: { text: '我不会' },
    idempotencyKey: 'answer-key-1',
  })
})

it('keeps the legacy body when no key is supplied', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response('{}'))
  vi.stubGlobal('fetch', fetch)
  await submitAnswer('question-1', '', undefined, 'skip')
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ answer: '', action: 'skip' })
})
