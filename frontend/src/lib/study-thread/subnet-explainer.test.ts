import { describe, expect, it } from 'vitest'

import { SUBNET_CHALLENGE_PROMPT, subnetExplainerArtifact, subnetLessonFor } from './subnet-explainer'

const MIGRATION_PROMPT = '换成 /26，192.168.1.62 和 192.168.1.65 的网络地址各是什么？它们在同一子网吗？'

describe('subnet example', () => {
  it('only attaches the lesson to the /24 question it was written for', () => {
    expect(subnetLessonFor(`  ${SUBNET_CHALLENGE_PROMPT}  `)).not.toBeNull()
    expect(subnetLessonFor(null)).toBeNull()
    expect(subnetLessonFor('')).toBeNull()
    expect(subnetLessonFor(MIGRATION_PROMPT)).toBeNull()
    expect(subnetLessonFor('随便一道题')).toBeNull()
  })

  it('keeps the /26 reference solution out of the explainer card', () => {
    // The card teaches the /24 vs /22 contrast; the migration answer is only
    // rendered after the learner submits (StudyThreadPage gates that text).
    const serialized = JSON.stringify(subnetExplainerArtifact)
    expect(serialized).not.toContain('192.168.1.64')
    expect(serialized).not.toContain('块大小')
    // A local preview claims no server-verified option binding: nothing here may
    // look like a judged choice.
    expect(subnetExplainerArtifact).not.toHaveProperty('practiceChoice')
    // No component claims to be a judged choice either.
    for (const node of subnetExplainerArtifact.document.components) {
      expect(node.component).not.toBe('choice')
    }
  })

  it('still carries the /24 vs /22 comparison so the breakpoint is visible', () => {
    const serialized = JSON.stringify(subnetExplainerArtifact)
    expect(serialized).toContain('192.168.1.0')
    expect(serialized).toContain('192.168.2.0')
    expect(serialized).toContain('192.168.0.0')
  })
})
