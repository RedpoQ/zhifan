const CURRENT_CAPABILITIES = [
  '单个文本型 PDF 上传与解析',
  '学习单元展示与来源信息查看',
  '检查题作答与基础反馈',
  '未掌握点写入与复习入口查看',
]

const NOT_AVAILABLE_YET = [
  '模型配置与 API Key 管理',
  '向量检索与语义召回',
  '账号系统与跨端同步',
  '高级供应商切换与远端配置',
]

export function SettingsPage() {
  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">设置</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">本地版设置说明</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          当前页面用于说明 v0.1-alpha 本地版的能力边界。P1 暂不提供真实模型配置、检索配置或账号配置。
        </p>
      </section>

      <section className="grid gap-4 lg:grid-cols-3">
        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前版本</p>
          <h2 className="mt-3 text-xl font-semibold text-[var(--ink)]">v0.1-alpha 本地版</h2>
          <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
            当前版本聚焦单个文本型 PDF 的最小学习闭环，不扩展到云同步、团队或高级 AI 配置。
          </p>
        </article>

        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)] lg:col-span-2">
          <p className="text-sm font-medium text-[var(--primary-dark)]">当前能力边界</p>
          <ul className="mt-4 grid gap-3 sm:grid-cols-2">
            {CURRENT_CAPABILITIES.map((item) => (
              <li
                key={item}
                className="rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--secondary)]"
              >
                {item}
              </li>
            ))}
          </ul>
        </article>
      </section>

      <section className="grid gap-4 xl:grid-cols-[1.15fr_0.85fr]">
        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <p className="text-sm font-medium text-[var(--primary-dark)]">暂未开放</p>
          <ul className="mt-4 space-y-3">
            {NOT_AVAILABLE_YET.map((item) => (
              <li
                key={item}
                className="rounded-[20px] border border-dashed border-[var(--border)] bg-[var(--surface-soft)] px-4 py-3 text-sm text-[var(--secondary)]"
              >
                {item}
              </li>
            ))}
          </ul>
        </article>

        <article className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
          <p className="text-sm font-medium text-[var(--primary-dark)]">说明</p>
          <div className="mt-4 space-y-3 text-sm leading-7 text-[var(--secondary)]">
            <p>本页当前不写入后端设置，也不会保存模型、检索或供应商参数。</p>
            <p>后续如果接入真实配置能力，会先补齐后端接口，再恢复对应前端表单。</p>
            <p>当前请以资料中心、学习地图、学习工作台和复习队列的真实链路为准。</p>
          </div>
        </article>
      </section>
    </div>
  )
}
