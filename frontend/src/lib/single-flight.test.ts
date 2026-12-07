import { describe, expect, it, vi } from 'vitest'

import { createOperationGate } from '@/lib/single-flight'

/** A promise the test settles explicitly, so in-flight order is under control. */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

describe('operation gate: one request per intent', () => {
  it('sends one request for a double click and hands both clicks one result', async () => {
    const gate = createOperationGate(() => 'key-1')
    const pending = deferred<string>()
    const task = vi.fn(() => pending.promise)

    const first = gate.run('submit-challenge', 'thread-1:prompt-1', task)
    const second = gate.run('submit-challenge', 'thread-1:prompt-1', task)

    expect(task).toHaveBeenCalledTimes(1)
    pending.resolve('committed')
    await expect(first).resolves.toBe('committed')
    await expect(second).resolves.toBe('committed')
    expect(task).toHaveBeenCalledTimes(1)
  })

  it('registers the flight before the task can call back into the gate', async () => {
    const gate = createOperationGate(() => 'key-1')
    const duplicateTask = vi.fn(async () => 'duplicate')
    let duplicate: Promise<string> | undefined
    const first = gate.run('save', 'same', async () => {
      duplicate = gate.run('save', 'same', duplicateTask)
      return 'saved'
    })

    await expect(first).resolves.toBe('saved')
    expect(duplicate).toBe(first)
    expect(duplicateTask).not.toHaveBeenCalled()
  })

  it('gives one intent one idempotency key and a changed intent a different one', async () => {
    const mint = vi.fn((operation: string) => `${operation}-key-${mint.mock.calls.length}`)
    const gate = createOperationGate(mint)

    await gate.run('note-save', 'body-a', async (key) => key)
    const repeated = await gate.run('note-save', 'body-a', async (key) => key)
    const edited = await gate.run('note-save', 'body-b', async (key) => key)

    expect(repeated).toBe('note-save-key-1')
    expect(edited).not.toBe(repeated)
    expect(mint).toHaveBeenCalledTimes(2)
  })

  it('reuses the key after a failure, so a retry replays instead of appending', async () => {
    const gate = createOperationGate((operation) => `${operation}-${Math.random()}`)
    const failing = vi.fn(async (key: string) => {
      throw new Error(`failed with ${key}`)
    })

    const firstKey = await gate
      .run('submit-challenge', 'thread-1:prompt-1', failing)
      .catch((reason: Error) => reason.message)
    const secondKey = await gate
      .run('submit-challenge', 'thread-1:prompt-1', failing)
      .catch((reason: Error) => reason.message)

    expect(secondKey).toBe(firstKey)
    expect(failing).toHaveBeenCalledTimes(2)
  })

  it('releases the in-flight slot so a later write of the same intent still runs', async () => {
    const gate = createOperationGate(() => 'key-1')
    const task = vi.fn(async () => 'ok')

    await gate.run('note-save', 'body-a', task)
    await gate.run('note-save', 'body-a', task)

    expect(task).toHaveBeenCalledTimes(2)
    expect(task.mock.calls).toEqual([['key-1'], ['key-1']])
  })

  it('mints a new key after retire(), because that intent is a new attempt', async () => {
    const gate = createOperationGate((operation) => `${operation}-${Math.random()}`)
    const keys: string[] = []
    const collect = async (key: string) => {
      keys.push(key)
      return key
    }

    await gate.run('challenge', 'thread-1', collect)
    await gate.run('challenge', 'thread-1', collect)
    gate.retire('challenge', 'thread-1')
    await gate.run('challenge', 'thread-1', collect)

    expect(keys[0]).toBe(keys[1])
    expect(keys[2]).not.toBe(keys[0])
  })

  it('keeps two concurrent intents apart instead of merging them', async () => {
    const gate = createOperationGate((operation) => `${operation}-${Math.random()}`)
    const first = deferred<string>()
    const second = deferred<string>()

    const a = gate.run('practice-pack', 'item-a', () => first.promise)
    const b = gate.run('practice-pack', 'item-b', () => second.promise)

    first.resolve('a')
    second.resolve('b')
    await expect(a).resolves.toBe('a')
    await expect(b).resolves.toBe('b')
  })
})
