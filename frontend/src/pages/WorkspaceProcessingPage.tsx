import { SourcePanel } from '@/components/source/SourcePanel'
import { WorkspaceSummary } from '@/components/workspace/WorkspaceSummary'
import { mockDocument } from '@/mock/documents'

export function WorkspaceProcessingPage() {
  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <WorkspaceSummary
          title="知返"
          description="当前前端已完成 React + Vite + TypeScript 初始化，并预留工作区、错题本、设置页的路由骨架。"
          meta={[
            `当前文档：${mockDocument.title}`,
            `已解析页数：${mockDocument.parsedPages}/${mockDocument.totalPages}`,
            `已生成片段：${mockDocument.chunkCount}`,
          ]}
        />
      </div>
      <SourcePanel description="文档解析完成后，这里将显示可追溯的原文出处。" />
    </div>
  )
}
