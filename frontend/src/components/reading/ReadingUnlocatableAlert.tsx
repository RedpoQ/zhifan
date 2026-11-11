import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowLeft, History } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

type ReadingUnlocatableAlertProps = {
  documentId?: string
}

export function ReadingUnlocatableAlert({ documentId }: ReadingUnlocatableAlertProps) {
  return (
    <div className="space-y-4">
      <Alert className="border-border bg-card">
        <AlertTriangle className="h-5 w-5 text-[var(--warning-text)]" />
        <AlertTitle className="text-base font-semibold">无法定位原文</AlertTitle>
        <AlertDescription className="mt-2 space-y-3">
          <p role="status" className="text-sm text-foreground">
            无法可靠定位原文；此处没有已验证引用。
          </p>
          <p className="text-xs text-muted-foreground">
            当前学习单元在该资料修订版本中缺少可靠的正文锚点或来源位置。您仍可查看已保存的历史记录或返回资料学习地图选择其他单元。
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-2">
            {documentId && (
              <>
                <Button variant="secondary" asChild className="gap-1.5">
                  <Link to={`/analysis/${documentId}`}>
                    <ArrowLeft className="h-3.5 w-3.5" />
                    返回学习地图
                  </Link>
                </Button>
                <Button variant="ghost" asChild className="gap-1.5">
                  <Link to={`/history/${documentId}`}>
                    <History className="h-3.5 w-3.5" />
                    查看资料历史
                  </Link>
                </Button>
              </>
            )}
          </div>
        </AlertDescription>
      </Alert>
    </div>
  )
}
