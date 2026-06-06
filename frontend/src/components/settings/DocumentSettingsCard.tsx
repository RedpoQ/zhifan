import { FolderOpen } from 'lucide-react'

type DocumentSettings = {
  storagePath: string
  localIndexPath: string
  autoExtractMetadata: boolean
}

type DocumentSettingsCardProps = {
  settings: DocumentSettings
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium text-[var(--ink)]">{label}</p>
      <div className="rounded-2xl border border-[var(--border)] bg-white px-4 py-3 text-sm text-[var(--secondary)]">
        {value}
      </div>
    </div>
  )
}

export function DocumentSettingsCard({ settings }: DocumentSettingsCardProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.04)] sm:p-8">
      <div className="flex items-center gap-3">
        <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
          <FolderOpen className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-[1.15rem] font-semibold text-[var(--ink)]">文档设置</h2>
          <p className="text-sm text-[var(--muted)]">管理本地文档和索引的静态存储位置展示。</p>
        </div>
      </div>

      <div className="mt-6 grid gap-5">
        <Field label="文档存储位置" value={settings.storagePath} />
        <Field label="本地索引存储位置" value={settings.localIndexPath} />
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-1">
              <p className="text-sm font-medium text-[var(--ink)]">自动提取元数据</p>
              <p className="text-sm text-[var(--muted)]">导入资料时自动补充标题、页数与基础来源信息。</p>
            </div>
            <span
              className={`inline-flex items-center rounded-full px-3 py-1 text-sm font-medium ${
                settings.autoExtractMetadata
                  ? 'border border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                  : 'border border-[var(--border)] bg-white text-[var(--secondary)]'
              }`}
            >
              {settings.autoExtractMetadata ? '开启' : '关闭'}
            </span>
          </div>
        </div>
      </div>
    </section>
  )
}
