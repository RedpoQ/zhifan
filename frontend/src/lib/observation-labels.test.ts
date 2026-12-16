import { expect, it } from 'vitest'
import { declinedActivityCopy } from './observation-labels'

it('keeps the two honest declarations apart and never calls either one a pass', () => {
  expect(declinedActivityCopy('skip')).toEqual({
    status: '已跳过（不表示错误）',
    raw: '已明确跳过，无回答',
    history: '已跳过',
  })
  expect(declinedActivityCopy('unknown_declared')).toEqual({
    status: '已声明暂时不会（不表示错误）',
    raw: '已声明暂时不会，无回答',
    history: '已声明不会',
  })
})

it('a real answer is not a declaration, so it has no declared copy', () => {
  expect(declinedActivityCopy('answer')).toBeNull()
  expect(declinedActivityCopy('unknown')).toBeNull()
  expect(declinedActivityCopy('performance')).toBeNull()
})
