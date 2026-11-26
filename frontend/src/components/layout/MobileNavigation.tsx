import { useEffect, useRef, type KeyboardEvent, type MouseEvent } from 'react'
import { Menu, X } from 'lucide-react'

import { Sidebar } from '@/components/layout/Sidebar'
import { Button } from '@/components/ui/button'

// Native modal dialog supplies focus containment, background inertness and Escape.
export function MobileNavigation({ onNavigationClose }: { onNavigationClose?: (restoreFocus: () => void) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  function restoreFocus() {
    const desktop = window.matchMedia?.('(min-width: 768px)').matches
    const target = desktop ? null : (trigger.current?.isConnected ? trigger.current : document.querySelector<HTMLButtonElement>('button[aria-controls="navigation-dialog"]'))
    const focusTarget = target ?? document.getElementById('main-content')
    focusTarget?.focus()
  }

  function close() {
    dialog.current?.close()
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
    const query = window.matchMedia('(min-width: 768px)')
    function onResize() {
      if (query.matches && dialog.current?.open) {
        dialog.current.close()
        document.getElementById('main-content')?.focus()
      }
    }
    query.addEventListener('change', onResize)
    return () => query.removeEventListener('change', onResize)
  }, [])

  return <div className="md:hidden">
    <Button ref={trigger} variant="ghost" aria-label="打开导航" aria-haspopup="dialog" aria-controls="navigation-dialog" onClick={() => dialog.current?.showModal()} className="h-11 w-11 p-0"><Menu aria-hidden="true" className="h-5 w-5" /></Button>
    <dialog ref={dialog} id="navigation-dialog" aria-labelledby="navigation-title" className="shell-navigation-dialog" onKeyDown={containFocus} onClick={(event) => { if (event.target === event.currentTarget) close() }} onCancel={(event) => { event.preventDefault(); close() }}>
      <div className="flex h-full flex-col bg-[var(--panel-bg)]">
        <div className="flex shrink-0 items-center justify-between px-4 py-2"><h2 id="navigation-title" className="font-semibold">导航</h2><Button variant="ghost" aria-label="关闭导航" onClick={close} autoFocus className="h-11 w-11 p-0"><X aria-hidden="true" className="h-5 w-5" /></Button></div>
        <Sidebar mobile onNavigate={onNavigate} />
      </div>
    </dialog>
  </div>
}
