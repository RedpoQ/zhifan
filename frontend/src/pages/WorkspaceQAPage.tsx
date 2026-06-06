import { SourcePanel } from '@/components/source/SourcePanel'
import { WorkspaceSummary } from '@/components/workspace/WorkspaceSummary'
import { mockQA } from '@/mock/qa'

export function WorkspaceQAPage() {
  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1">
        <WorkspaceSummary
          title="问答与溯源"
          description={mockQA.question}
          meta={[`引用数量：${mockQA.citations.length}`, '顶部高亮已接入', '后续可扩展问答组件']}
        />
      </div>
      <SourcePanel description="右侧原文出处区域已预留，后续阶段将在这里渲染页码、章节和原文片段。" />
    </div>
  )
}
