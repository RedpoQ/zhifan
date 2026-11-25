import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadCoachPane } from '@/components/study-thread/ThreadCoachPane'
import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability, type AgentCapability } from '@/lib/clients/agent'
import { MODEL_GUIDANCE_SETTINGS_TAB, modelGuidance } from '@/lib/model-guidance'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    getAgentCapability: vi.fn(),
  }
})

const getCapabilityMock = vi.mocked(getAgentCapability)

function renderCoachPane() {
  return render(
    <MemoryRouter>
      <ThreadCoachPane
        threadId="thread-coach-1"
        onPrepareSend={vi.fn().mockResolvedValue(undefined)}
        onStartNewConditionChallenge={vi.fn().mockResolvedValue(undefined)}
        onCaptureCheckpoint={vi.fn()}
      />
    </MemoryRouter>,
  )
}

describe('ThreadCoachPane readiness gating (#157)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    agentSession.reset()
  })

  it.each<{
    label: string
    cap: AgentCapability
    reason: 'no_runtime' | 'no_profile' | 'no_active_provider' | 'no_credential'
  }>([
    {
      label: 'no_runtime',
      cap: { runtime_ready: false, profile_ready: false, credential_configured: false, reason: 'no_runtime' },
      reason: 'no_runtime',
    },
    {
      label: 'no_profile',
      cap: { runtime_ready: true, profile_ready: false, credential_configured: false, reason: 'no_profile' },
      reason: 'no_profile',
    },
    {
      label: 'no_active_provider',
      cap: {
        runtime_ready: true,
        profile_ready: true,
        credential_configured: false,
        reason: 'no_active_provider',
        selectionReady: false,
      },
      reason: 'no_active_provider',
    },
    {
      label: 'no_credential',
      cap: { runtime_ready: true, profile_ready: true, credential_configured: false, reason: 'no_credential' },
      reason: 'no_credential',
    },
  ])('collapses mode toggles, chips, and input when model is $label', async ({ cap, reason }) => {
    getCapabilityMock.mockResolvedValue(cap)
    renderCoachPane()

    const banner = await screen.findByTestId('thread-coach-unavailable')
    expect(banner).toHaveAttribute('data-state', reason)
    expect(banner).toHaveTextContent(modelGuidance(reason).title)

    expect(screen.queryByRole('group', { name: '教学节奏' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('快捷教学切换')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

    const action = modelGuidance(reason).action
    if (action) {
      const link = within(banner).getByRole('link', { name: action })
      expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
      expect(link.className).toContain('bg-[var(--primary)]')
    } else {
      expect(within(banner).queryByRole('link')).toBeNull()
    }
  })

  it('shows teaching modes, quick chips, and input when model is ready', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    renderCoachPane()

    expect(await screen.findByRole('group', { name: '教学节奏' })).toBeInTheDocument()
    expect(screen.getByLabelText('快捷教学切换')).toBeInTheDocument()
    expect(screen.getByLabelText('向 AI 教练提问或试讲你的想法')).toBeInTheDocument()
    expect(screen.queryByTestId('thread-coach-unavailable')).not.toBeInTheDocument()
  })
})
