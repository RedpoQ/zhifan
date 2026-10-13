import { Link } from 'react-router-dom'
import { AlertCircle, RefreshCw, ArrowLeft } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

type ReadingErrorAlertProps = {
  error: string
  documentId?: string
  onRetry?: () => void
}

export function ReadingErrorAlert({ error, documentId, onRetry }: ReadingErrorAlertProps) {
  return (
    <div className="space-y-4">
      <Alert variant="destructive" role="region" aria-label="读取正文错误">
        <AlertCircle className="h-5 w-5" />
        <AlertTitle className="text-base font-semibold">读取正文失败</AlertTitle>
        <AlertDescription className="mt-2 space-y-3">
          <p role="alert" className="text-sm">
            {error}
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-2">
            {onRetry && (
              <Button
                type="button"
                variant="secondary"
                onClick={onRetry}
                className="gap-1.5"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                重新尝试
              </Button>
            )}
            {documentId && (
              <Button variant="secondary" asChild className="gap-1.5">
                <Link to={`/analysis/${documentId}`}>
                  <ArrowLeft className="h-3.5 w-3.5" />
                  返回学习地图
                </Link>
              </Button>
            )}
          </div>
        </AlertDescription>
      </Alert>
    </div>
  )
}
