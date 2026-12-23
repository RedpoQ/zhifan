import { forwardRef, useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'

import { ZoomLightbox, ZoomTriggerButton } from '@/components/ui/zoom-lightbox'
import {
  clampExplainerFrameHeight,
  EXPLAINER_FRAME_DEFAULT_HEIGHT,
  isMessageFromFrame,
  parseExplainerHeightMessage,
} from '@/components/workspace-host/explainer-frame-protocol'
import { interactiveFrameSrcDoc } from '@/lib/workspace/explainer-artifact'

export interface ExplainerSandboxFrameProps {
  title: string
  html: string
  testId?: string
}

/**
 * 受控沙箱讲解 iframe：
 * - 始终使用 `sandbox="allow-scripts"`（无 `allow-same-origin`）；
 * - 使用 `useLayoutEffect` 同步挂接 `zhifan:explainer-height` 监听，避免 `srcDoc`
 *   首帧上报高度先于被动 `useEffect` 到达而丢消息；
 * - 高度状态按 `srcDoc` 绑定，切换模型/修订时自然复位，不在 effect 中同步 setState。
 */
export const ExplainerSandboxFrame = forwardRef<HTMLIFrameElement, ExplainerSandboxFrameProps>(
  function ExplainerSandboxFrame({ title, html, testId }, forwardedRef) {
    const internalRef = useRef<HTMLIFrameElement | null>(null)
    const srcDoc = useMemo(() => interactiveFrameSrcDoc(html), [html])
    const [zoomOpen, setZoomOpen] = useState(false)
    const [measured, setMeasured] = useState<{
      srcDoc: string
      height: number
      clamped: boolean
    } | null>(null)

    const setFrameRef = useCallback(
      (node: HTMLIFrameElement | null) => {
        internalRef.current = node
        if (typeof forwardedRef === 'function') {
          forwardedRef(node)
        } else if (forwardedRef) {
          forwardedRef.current = node
        }
      },
      [forwardedRef],
    )

    useLayoutEffect(() => {
      function handleMessage(event: MessageEvent) {
        if (!isMessageFromFrame(event, internalRef.current)) return
        const reportedHeight = parseExplainerHeightMessage(event.data)
        if (reportedHeight === null) return
        const next = clampExplainerFrameHeight(reportedHeight)
        setMeasured((prev) =>
          prev &&
          prev.srcDoc === srcDoc &&
          prev.height === next.height &&
          prev.clamped === next.clamped
            ? prev
            : { srcDoc, height: next.height, clamped: next.clamped },
        )
      }

      window.addEventListener('message', handleMessage)
      return () => {
        window.removeEventListener('message', handleMessage)
      }
    }, [srcDoc])

    const active = measured && measured.srcDoc === srcDoc ? measured : null
    const frameHeight = active ? active.height : EXPLAINER_FRAME_DEFAULT_HEIGHT
    const clamped = active ? active.clamped : false

    return (
      <>
        <div className="w-full min-w-0 overflow-hidden [overflow-anchor:none] rounded-card border border-[var(--border)] bg-[var(--panel-bg)]">
          <div className="flex items-center justify-end border-b border-[var(--border-soft)] bg-[var(--surface)] px-3 py-1">
            <ZoomTriggerButton
              ariaLabel="放大查看图解"
              testId={testId ? `${testId}-zoom` : 'explainer-frame-zoom'}
              onClick={() => setZoomOpen(true)}
            />
          </div>
          <iframe
            ref={setFrameRef}
            title={title}
            sandbox="allow-scripts"
            srcDoc={srcDoc}
            style={{ height: `${frameHeight}px` }}
            data-testid={testId}
            data-frame-height={frameHeight}
            data-frame-clamped={clamped ? 'true' : 'false'}
            className="block w-full border-0 bg-transparent"
          />
        </div>
        <ZoomLightbox
          open={zoomOpen}
          onOpenChange={setZoomOpen}
          title={title}
          testId="explainer-zoom-lightbox"
        >
          <iframe
            title={`${title}（放大视图）`}
            sandbox="allow-scripts"
            srcDoc={srcDoc}
            style={{ height: `${frameHeight}px` }}
            data-testid="explainer-zoom-iframe"
            className="block w-full border-0 bg-transparent"
          />
        </ZoomLightbox>
      </>
    )
  },
)
