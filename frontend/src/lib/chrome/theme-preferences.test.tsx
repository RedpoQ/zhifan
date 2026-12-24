import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  DEFAULT_THEME_PREFERENCE,
  getThemePreference,
  initThemePreference,
  resolveTheme,
  setThemePreference,
  THEME_OPTIONS,
  THEME_STORAGE_KEY,
} from '@/lib/chrome/theme-preferences'
import { SettingsPage } from '@/pages/SettingsPage'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

describe('theme preferences', () => {
  beforeEach(() => {
    window.localStorage.clear()
    document.documentElement.removeAttribute('data-theme')
    document.documentElement.style.colorScheme = ''
    vi.stubGlobal('matchMedia', () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    initThemePreference()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    setThemePreference(DEFAULT_THEME_PREFERENCE)
  })

  it('defaults to paper and persists selected theme', () => {
    expect(getThemePreference()).toBe('paper')
    expect(document.documentElement).toHaveAttribute('data-theme', 'paper')

    setThemePreference('ink')
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('ink')
    expect(document.documentElement).toHaveAttribute('data-theme', 'ink')
    expect(document.documentElement.style.colorScheme).toBe('dark')
  })

  it('resolves system theme from prefers-color-scheme', () => {
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    expect(resolveTheme('system')).toBe('ink')
    setThemePreference('system')
    expect(document.documentElement).toHaveAttribute('data-theme', 'ink')
  })

  it('publishes the resolved background to the desktop title bar theme color', () => {
    const meta = () => document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    expect(meta()?.content).toBe('#F8F8F7')

    setThemePreference('ink')
    expect(meta()?.content).toBe('#141414')

    setThemePreference('clean')
    expect(meta()?.content).toBe('#FAFAFA')

    setThemePreference('paper')
    expect(meta()?.content).toBe('#F8F8F7')
  })

  it('renders theme preview swatches without an inner frame border', () => {
    render(
      <MemoryRouter initialEntries={['/settings']}>
        <SettingsPage />
      </MemoryRouter>,
    )

    for (const { id } of THEME_OPTIONS) {
      const radio = screen.getByTestId(`theme-option-${id}`)
      const preview = radio.closest('label')?.querySelector('span[aria-hidden="true"]')
      expect(preview).not.toBeNull()
      expect(preview?.className).not.toMatch(/(^|\s)border(\s|$)/)
    }
  })

  it('renders interactive theme selector in SettingsPage and switches theme', () => {
    render(
      <MemoryRouter initialEntries={['/settings']}>
        <SettingsPage />
      </MemoryRouter>,
    )

    const paperRadio = screen.getByTestId('theme-option-paper')
    const sageRadio = screen.getByTestId('theme-option-sage')
    expect(paperRadio).toHaveAttribute('aria-checked', 'true')
    expect(sageRadio).toHaveAttribute('aria-checked', 'false')

    fireEvent.click(sageRadio)
    expect(sageRadio).toHaveAttribute('aria-checked', 'true')
    expect(document.documentElement).toHaveAttribute('data-theme', 'sage')
  })
})
