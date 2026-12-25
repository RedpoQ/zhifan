import { useState } from 'react'

import { nextIdempotencyKey } from '@/lib/clients/study-threads'

export type OperationGate = {
  /** Join an in-flight write and reuse its key for retries of the same intent. */
  run: <T>(operation: string, intent: string, task: (key: string) => Promise<T>) => Promise<T>
  /** Forget a completed intent when a later identical payload can be a new write. */
  retire: (operation: string, intent: string) => void
}

function identityOf(operation: string, intent: string): string {
  return JSON.stringify([operation, intent])
}

export function createOperationGate(
  mint: (operation: string) => string = nextIdempotencyKey,
): OperationGate {
  const keys = new Map<string, string>()
  const inFlight = new Map<string, Promise<unknown>>()

  return {
    run<T>(
      operation: string,
      intent: string,
      task: (idempotencyKey: string) => Promise<T>,
    ): Promise<T> {
      const identity = identityOf(operation, intent)
      const running = inFlight.get(identity)
      if (running) return running as Promise<T>

      let key = keys.get(identity)
      if (key === undefined) {
        key = mint(operation)
        keys.set(identity, key)
      }

      let resolve!: (result: Promise<T>) => void
      let reject!: (reason: unknown) => void
      const started = new Promise<T>((complete, fail) => {
        resolve = complete
        reject = fail
      })
      const settled = started.finally(() => inFlight.delete(identity))
      inFlight.set(identity, settled)
      try {
        resolve(task(key))
      } catch (reason) {
        reject(reason)
      }
      return settled
    },

    retire(operation: string, intent: string): void {
      keys.delete(identityOf(operation, intent))
    },
  }
}

/** 一个组件实例一个 gate：键与在飞状态跟着这次挂载，不跨实例共享。 */
export function useOperationGate(): OperationGate {
  // 惰性初始化只跑一次，也不需要像 ref 那样在 render 里读 `current`。
  const [gate] = useState(() => createOperationGate())
  return gate
}
