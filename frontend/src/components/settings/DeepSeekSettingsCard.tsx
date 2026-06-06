import { Cpu, KeyRound, Sparkles } from 'lucide-react'

type DeepSeekSettings = {
  apiBaseUrl: string
  apiKey: string
  defaultModel: string
  qualityModel: string
  thinkingMode: boolean
}

type DeepSeekSettingsCardProps = {
  settings: DeepSeekSettings
}

function maskSecret(secret: string) {
  if (!secret) {
    return '••••••••••••••••'
  }

  return `${secret.slice(0, 2)}${'•'.repeat(Math.max(secret.length - 2, 6))}`
}

function FieldLabel({ label, hint }: { label: string; hint?: string }) {
  return (
    <div className="mb-2 space-y-1">
      <p className="text-sm font-medium text-[var(--ink)]">{label}</p>
      {hint ? <p className="text-xs text-[var(--muted)]">{hint}</p> : null}
    </div>
  )
}

function StaticField({ value, secret = false }: { value: string; secret?: boolean }) {
  return (
    <div className="rounded-2xl border border-[var(--border)] bg-white px-4 py-3 text-[15px] text-[var(--ink)] shadow-[inset_0_1px_0_rgba(255,255,255,0.6)]">
      {secret ? maskSecret(value) : value}
    </div>
  )
}

export function DeepSeekSettingsCard({ settings }: DeepSeekSettingsCardProps) {
  return (
    <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_16px_36px_rgba(17,24,39,0.05)] sm:p-8">
      <div className="flex items-center gap-3">
        <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
          <Cpu className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-[1.15rem] font-semibold text-[var(--ink)]">DeepSeek API 配置</h2>
          <p className="text-sm text-[var(--muted)]">配置本地问答与题目生成所需的基础模型参数。</p>
        </div>
      </div>

      <div className="mt-6 space-y-5">
        <div>
          <FieldLabel label="API 地址" hint="API Base URL" />
          <StaticField value={settings.apiBaseUrl} />
        </div>

        <div>
          <FieldLabel label="API 密钥" hint="以掩码形式展示，不做在线验证" />
          <StaticField value={settings.apiKey} secret />
        </div>

        <div className="grid gap-5 lg:grid-cols-2">
          <div>
            <FieldLabel label="默认模型" />
            <StaticField value={settings.defaultModel} />
          </div>
          <div>
            <FieldLabel label="高质量模型" />
            <StaticField value={settings.qualityModel} />
          </div>
        </div>

        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-sm font-medium text-[var(--ink)]">
                <Sparkles className="h-4 w-4 text-[var(--primary)]" />
                <span>思考模式</span>
              </div>
              <p className="text-sm text-[var(--muted)]">复杂问题回答时可切换更充分的推理模式。</p>
            </div>
            <span
              className={`inline-flex items-center rounded-full px-3 py-1 text-sm font-medium ${
                settings.thinkingMode
                  ? 'border border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                  : 'border border-[var(--border)] bg-white text-[var(--secondary)]'
              }`}
            >
              {settings.thinkingMode ? '开启' : '关闭'}
            </span>
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 text-sm text-[var(--muted)]">
          <KeyRound className="h-4 w-4 text-[var(--primary)]" />
          <span>当前为本地静态展示，不保存真实配置</span>
        </div>
      </div>
    </section>
  )
}
