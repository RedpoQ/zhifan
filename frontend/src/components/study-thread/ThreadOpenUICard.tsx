import { useEffect, useMemo } from 'react'

import { onSubmit, resolveArtifact } from '@/components/layout/workspace-registry'
import { createOpenUIAdapter, OpenUIView } from '@/components/workspace-host/openui'
import type { subnetExplainerArtifact } from '@/lib/study-thread/subnet-explainer'

export function ThreadOpenUICard({ artifactId, localArtifact }: {
  artifactId: string
  localArtifact?: typeof subnetExplainerArtifact
}) {
  const adapter = useMemo(
    () =>
      createOpenUIAdapter(
        { paneId: 'thread-center', tabId: `openui-${artifactId}` },
        localArtifact
          ? { resolveArtifact: async () => localArtifact }
          : { resolveArtifact, onSubmit },
      ),
    [artifactId, localArtifact],
  )

  useEffect(() => {
    void adapter.load({ kind: 'openui', id: artifactId })
    return () => {
      adapter.release()
    }
  }, [adapter, artifactId])

  return (
    <OpenUIView
      content={{ kind: 'openui', id: artifactId }}
      paneId="thread-center"
      tabId={`openui-${artifactId}`}
      active
      adapter={adapter}
    />
  )
}
