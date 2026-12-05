import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'

export function ReadingSkeleton() {
  return (
    <div className="space-y-6" data-testid="reading-skeleton">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Skeleton className="h-6 w-72" />
        <div className="flex gap-2">
          <Skeleton className="h-9 w-24" />
          <Skeleton className="h-9 w-32" />
        </div>
      </div>

      <div className="space-y-2">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-4 w-48" />
        <p className="text-sm text-muted-foreground">正在读取正文…</p>
      </div>

      <div className="grid items-start gap-6 @[920px]:grid-cols-[minmax(0,1fr)_20rem]">
        <Card>
          <CardHeader>
            <Skeleton className="h-5 w-40" />
            <Skeleton className="h-4 w-60" />
          </CardHeader>
          <CardContent className="space-y-4">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-[90%]" />
            <Skeleton className="h-4 w-[95%]" />
            <Skeleton className="h-32 w-full" />
            <Skeleton className="h-4 w-[85%]" />
          </CardContent>
        </Card>

        <Card className="hidden xl:block">
          <CardHeader>
            <Skeleton className="h-5 w-32" />
          </CardHeader>
          <CardContent className="space-y-3">
            <Skeleton className="h-28 w-full" />
            <Skeleton className="h-28 w-full" />
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
