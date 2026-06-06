import { SourcePanel } from '@/components/source/SourcePanel'
import { DocumentStatusCard } from '@/components/workspace/DocumentStatusCard'
import { ProcessingCard } from '@/components/workspace/ProcessingCard'
import { mockDocument } from '@/mock/documents'

export function WorkspaceProcessingPage() {
  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <ProcessingCard document={mockDocument} />
        <DocumentStatusCard document={mockDocument} />
      </div>
      <SourcePanel
        empty
        description="文档解析完成后，这里将显示可追溯的原文出处。"
      />
    </div>
  )
}
