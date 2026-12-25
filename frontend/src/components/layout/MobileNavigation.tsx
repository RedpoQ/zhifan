import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { Menu, X } from 'lucide-react'

import { Sidebar } from '@/components/layout/Sidebar'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'

const DESKTOP_MEDIA_QUERY = '(min-width: 768px)'

// Native modal dialog supplies focus containment, background inertness and Escape.
export function MobileNavigation({ onNavigationClose }: { onNavigationClose?: (restoreFocus: () => void) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)

  function openNavigation() {
    const element = dialog.current
    if (!element || element.open || window.matchMedia?.(DESKTOP_MEDIA_QUERY).matches) return
    // The close button is already available for the native focusing steps.
    element.showModal()
    setOpen(element.open)
  }

  function restoreFocus() {
    const desktop = window.matchMedia?.(DESKTOP_MEDIA_QUERY).matches
    const target = desktop ? null : (trigger.current?.isConnected ? trigger.current : document.querySelector<HTMLButtonElement>('button[aria-controls="navigation-dialog"]'))
    const focusTarget = target ?? document.getElementById('main-content')
    focusTarget?.focus()
  }

  function close() {
    dialog.current?.close()
    setOpen(false)
    restoreFocus()
  }

  function onNavigate(event?: MouseEvent<HTMLAnchorElement>) {
    // Match Router's same-tab click eligibility before closing or owing focus.
    if (
      event &&
      (event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.altKey ||
        event.ctrlKey ||
        event.shiftKey ||
        (event.currentTarget.target && event.currentTarget.target !== '_self'))
    ) {
      return
    }
    close()
    // The shell survives both trigger variants and restores focus after route commit.
    onNavigationClose?.(restoreFocus)
  }

  function containFocus(event: KeyboardEvent<HTMLDialogElement>) {
    if (event.key !== 'Tab') return
    const targets = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled), a[href]'))
    const first = targets[0]
    const last = targets.at(-1)
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last?.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first?.focus()
    }
  }

  useEffect(() => {
    if (!window.matchMedia) return
    const query = window.matchMedia(DESKTOP_MEDIA_QUERY)
    function onResize() {
      if (query.matches && dialog.current?.open) {
        dialog.current.close()
        setOpen(false)
        document.getElementById('main-content')?.focus()
      }
    }
    query.addEventListener('change', onResize)
    return () => query.removeEventListener('change', onResize)
  }, [])

  return <div className="shell-no-drag md:hidden">
    <Button ref={trigger} variant="ghost" aria-label="打开导航" aria-haspopup="dialog" aria-controls="navigation-dialog" onClick={openNavigation} className="h-11 w-11 p-0"><Icon icon={Menu} /></Button>
    <dialog ref={dialog} id="navigation-dialog" aria-labelledby="navigation-title" className="shell-navigation-dialog" onKeyDown={containFocus} onClick={(event) => { if (event.target === event.currentTarget) close() }} onCancel={(event) => { event.preventDefault(); close() }} onClose={(event) => {
      // A queued close event can arrive after the dialog has reopened.
      if (!event.currentTarget.open) setOpen(false)
    }}>
      <div className="flex h-full flex-col bg-[var(--panel-bg)]">
        <div className="flex shrink-0 items-center justify-between px-4 py-2"><h2 id="navigation-title" className="font-semibold">导航</h2><Button variant="ghost" aria-label="关闭导航" onClick={close} autoFocus className="h-11 w-11 p-0"><Icon icon={X} /></Button></div>
        {open ? <Sidebar mobile onNavigate={onNavigate} /> : null}
      </div>
    </dialog>
  </div>
}
