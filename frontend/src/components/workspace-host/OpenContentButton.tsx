/**
 * 标签条上的**唯一**「打开内容」入口（＋）。
 *
 * 为什么在标签条里而不是某个页面里：顶栏/分区标签条是用户已经在工作区时唯一
 * 常驻的位置；没有标签时它也必须可用，否则空工作区只剩下面那张空态卡可以走。
 * 所以这个按钮随 `TabStrip` 出现（单分区时在中央顶栏，分屏时在每个分区里），
 * 打开的内容进**这个标签条所属的分区**，不是「碰巧的焦点分区」。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2、§5）：
 * - 读取只走既有 client：`lib/api.getDocuments` / `lib/clients/notes.listNotes` /
 *   `lib/api.getLearningUnits`。不 `fetch`、不新增后端参数、不发明第二个资料/笔记列表；
 * - 打开只走 `lib/workspace/open-content.openContent`（同一资源只切焦点、不复制标签），
 *   不新建 tab 状态、不写布局；
 * - 不创建内容：这里没有「新建笔记」，也没有「先建后开」。空列表就说还什么都没有。
 *
 * 笔记列表按既有分页读（`limit` + `offset` + `total`）：读一页不是读全部，所以
 * 保留 `total` 并给显式「加载更多」，超过一页的笔记不会在 ＋ 里静默不可达。
 *
 * 模态外壳复用仓库既有的原生 `<dialog>` + `showModal()` 模式（同 `MobileNavigation`）：
 * 焦点遏制、背景 inert、top-layer 与 Escape→`cancel` 都是浏览器行为，这里不再手写
 * 一份 Tab 陷阱。本组件只保留**业务焦点交接**（换层、分页读完）与「取消回 ＋」。
 *
 * 资料为什么是两步：工作区里可显示的资料内容是**学习单元**（`reading` 引用）。
 * 选一份资料后必须由用户选哪个单元，不能猜一个「第一个单元」替用户决定；
 * 所以第二步只列这份资料自己的单元，返回上一级是显式动作。
 */

import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, Plus, X } from 'lucide-react'

import { getDocuments, getLearningUnits } from '@/lib/api'
import type { DocumentListItem, LearningUnitResponse } from '@/lib/api-types'
import { listNotes, type NoteRecord } from '@/lib/clients/notes'
import { contentKindLabel } from '@/lib/workspace/content-ref'
import { openContent } from '@/lib/workspace/open-content'
import type { WorkspaceStore } from '@/lib/workspace/workspace-store'
import { reportTabTitle } from './tab-titles'

/** 列表一次读多少条：沿用笔记页的 50，不新增后端参数。 */
const PICKER_LIMIT = 50

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

export interface OpenContentButtonProps {
  paneId: string
  store: WorkspaceStore
}

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

function documentLabel(document: DocumentListItem): string {
  return document.title || document.fileName || '未命名资料'
}

function noteLabel(note: NoteRecord): string {
  return note.title || '未命名笔记'
}

function unitLabel(unit: LearningUnitResponse): string {
  return unit.title || '未命名单元'
}

export function OpenContentButton({ paneId, store }: OpenContentButtonProps) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)

  function close() {
    setOpen(false)
    // 取消、关闭、选中之后的焦点都还给它自己的入口：焦点不掉到 body。
    triggerRef.current?.focus()
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label="打开内容"
        title="打开内容"
        aria-haspopup="dialog"
        aria-expanded={open}
        data-testid={`open-content-trigger-${paneId}`}
        onClick={() => setOpen(true)}
        className="flex h-7 shrink-0 items-center gap-1 rounded-control px-2 text-xs text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--primary)]"
      >
        <Plus aria-hidden="true" className="h-4 w-4" />
        <span className="hidden sm:inline">打开内容</span>
      </button>
      {open ? <OpenContentDialog paneId={paneId} store={store} onClose={close} /> : null}
    </>
  )
}

interface OpenContentDialogProps {
  paneId: string
  store: WorkspaceStore
  onClose: () => void
}

function OpenContentDialog({ paneId, store, onClose }: OpenContentDialogProps) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDialogElement>(null)
  // 三份列表各自一份状态：一份失败不能说成「没有内容」，也不吞掉另外两份。
  const [documents, setDocuments] = useState<Loaded<DocumentListItem[]>>({ status: 'loading' })
  const [notes, setNotes] = useState<Loaded<NoteRecord[]>>({ status: 'loading' })
  // 分页游标：`notesTotal` 是后端说的总数，`notesOffset` 是**已经请求过**的条数。
  // 两者都在这里，UI 才能区分「只有这么多」和「还有没读的」。
  const [notesTotal, setNotesTotal] = useState(0)
  const [notesOffset, setNotesOffset] = useState(0)
  const [moreNotes, setMoreNotes] = useState<'idle' | 'loading' | 'error'>('idle')
  const [moreNotesError, setMoreNotesError] = useState<string | null>(null)
  // 单调递增的请求令牌：换层/重读/关闭之后，在途响应作废，不把旧页拼进新列表。
  const noteRequestToken = useRef(0)
  // 从二级返回一级时要回到的那一行（被点掉的行卸载后，焦点不能掉到 body）。
  const returnFocusTestId = useRef<string | null>(null)
  // 分页读完后要接管的行：读完最后一页时 footer（连同按钮）会消失，焦点不能掉 body。
  const focusAfterLoad = useRef<string | null>(null)
  // 第二步：选中的资料与它的学习单元。`null` 表示停在第一级。
  const [unitStep, setUnitStep] = useState<{
    document: DocumentListItem
    units: Loaded<LearningUnitResponse[]>
  } | null>(null)
  const [stepDir, setStepDir] = useState<'forward' | 'back' | null>(null)
  const [documentAttempt, setDocumentAttempt] = useState(0)
  const [noteAttempt, setNoteAttempt] = useState(0)
  const [unitAttempt, setUnitAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    getDocuments()
      .then((result) => {
        if (!cancelled) setDocuments({ status: 'ready', data: result.documents })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setDocuments({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [documentAttempt])

  useEffect(() => {
    const token = ++noteRequestToken.current
    listNotes({ limit: PICKER_LIMIT })
      .then((result) => {
        if (token !== noteRequestToken.current) return
        setNotes({ status: 'ready', data: result.items })
        setNotesTotal(result.total)
        setNotesOffset(result.items.length)
        setMoreNotes('idle')
        setMoreNotesError(null)
      })
      .catch((reason: unknown) => {
        if (token !== noteRequestToken.current) return
        setNotes({ status: 'error', message: describeError(reason) })
      })
    return () => {
      // 卸载或重读：让这一轮的在途分页响应作废。
      noteRequestToken.current += 1
    }
  }, [noteAttempt])

  const unitDocumentId = unitStep?.document.id ?? null

  useEffect(() => {
    if (unitDocumentId === null) return
    let cancelled = false
    getLearningUnits(unitDocumentId)
      .then((result) => {
        if (cancelled) return
        setUnitStep((current) =>
          current && current.document.id === unitDocumentId
            ? { ...current, units: { status: 'ready', data: result.units } }
            : current,
        )
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        const message = describeError(reason)
        setUnitStep((current) =>
          current && current.document.id === unitDocumentId
            ? { ...current, units: { status: 'error', message } }
            : current,
        )
      })
    return () => {
      cancelled = true
    }
  }, [unitAttempt, unitDocumentId])

  // 读完一段之后接住焦点：footer 可能因为「已全部加载」而整块消失，按钮被卸载时
  // 浏览器会把焦点交给 body。这里把它交给列表里仍然存在的那一行。
  useEffect(() => {
    const testId = focusAfterLoad.current
    if (!testId) return
    focusAfterLoad.current = null
    const root = dialogRef.current
    if (!root) return
    const target = Array.from(root.querySelectorAll<HTMLElement>('[data-testid]')).find(
      (element) => element.dataset.testid === testId,
    )
    target?.focus()
  }, [notes])

  // 原生模态：`showModal()` 把面板放进 top layer（背景 inert、焦点遏制、Escape 由
  // 浏览器变成 `cancel` 事件）。组件条件挂载，所以在这里打开一次。
  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog || dialog.open) return
    dialog.showModal()
  }, [])

  /**
   * **业务**焦点交接（不是通用 Tab 陷阱）：焦点必须跟着层级走。进入二级或返回一级
   * 时被点的那一行会卸载，浏览器会把焦点丢给 `body`，原生 modal 的键盘可达性也随之
   * 断掉。所以每次换层后把焦点放回新层里可用的控件：返回一级优先回到原来那份资料，
   * 进入二级落在「返回」上（它是新层 DOM 里的第一个按钮）。
   */
  const levelKey = unitStep?.document.id ?? 'list'
  useEffect(() => {
    const root = dialogRef.current
    if (!root) return
    const remembered = returnFocusTestId.current
      ? (Array.from(root.querySelectorAll<HTMLElement>('[data-testid]')).find(
          (element) => element.dataset.testid === returnFocusTestId.current,
        ) ?? null)
      : null
    const target = remembered ?? root.querySelector<HTMLElement>('button:not(:disabled)')
    target?.focus()
  }, [levelKey])

  /** 所有关闭路径共用：先走原生 `close()`（退出 top layer），再由宿主卸载并还焦点。 */
  function requestClose() {
    dialogRef.current?.close()
    onClose()
  }

  /**
   * 读下一段：沿用既有分页参数（`offset = 已请求条数`），按 id 合并去重。
   * 失败只是「这一段没读到」，已读到的页与入口都保留，可以重试。
   */
  async function loadMoreNotes() {
    if (notes.status !== 'ready' || moreNotes === 'loading') return
    if (notesOffset >= notesTotal) return
    const token = ++noteRequestToken.current
    setMoreNotes('loading')
    setMoreNotesError(null)
    try {
      const result = await listNotes({ limit: PICKER_LIMIT, offset: notesOffset })
      if (token !== noteRequestToken.current) return
      // 单遍合并并在**接受时**记入 seen：既去掉与旧页重复的条目，也去掉新页内部
      // 自身的重复（只按旧页做 filter 会漏掉后一种）。
      const seen = new Set(notes.data.map((note) => note.id))
      const added: NoteRecord[] = []
      const merged = [...notes.data]
      for (const note of result.items) {
        if (seen.has(note.id)) continue
        seen.add(note.id)
        added.push(note)
        merged.push(note)
      }
      setNotes({ status: 'ready', data: merged })
      setNotesTotal(result.total)
      // 空页也把游标推到总数：总数说还有、请求却永远返回空时不会死循环。
      setNotesOffset(result.items.length === 0 ? result.total : notesOffset + result.items.length)
      setMoreNotes('idle')
      // 全部读完时 footer 会连着按钮一起消失：焦点交给新读到的第一行，没有新行
      // 就交给最后一行。留在 dialog 里，Escape/Tab 才还收得到。
      const focusTarget = added[0] ?? merged[merged.length - 1]
      focusAfterLoad.current = focusTarget ? `open-content-note-${focusTarget.id}` : null
    } catch (reason) {
      if (token !== noteRequestToken.current) return
      setMoreNotes('error')
      setMoreNotesError(describeError(reason))
    }
  }

  function openNote(note: NoteRecord) {
    const content = { kind: 'note', id: note.id, revision: note.revision } as const
    // 列表里已经有真实标题：打开时就登记，标签不必先闪一帧 kind 名 + pending。
    // 标题缓存的所有者仍是 `tab-titles`（视图加载完成后会再报一次同一个标题）。
    reportTabTitle(content, note.title)
    openContent(content, store, { paneId })
    onClose()
  }

  function openUnit(document: DocumentListItem, unit: LearningUnitResponse) {
    const content = { kind: 'reading', documentId: document.id, unitId: unit.id } as const
    // 阅读视图本身目前没有标题回调（本轮不扩写所有 reading 入口），选中的这份
    // 单元名在做选择时就已经读到了，所以在这里登记同一个缓存，不新增请求。
    reportTabTitle(content, unit.title)
    openContent(content, store, { paneId })
    onClose()
  }

  // 重试是用户动作，加载态在这里显式复位；effect 里只发请求（不在 effect 里 setState）。
  function retryDocuments() {
    setDocuments({ status: 'loading' })
    setDocumentAttempt((value) => value + 1)
  }

  function retryNotes() {
    setNotes({ status: 'loading' })
    setNoteAttempt((value) => value + 1)
  }

  function retryUnit() {
    setUnitStep((current) => (current ? { ...current, units: { status: 'loading' } } : current))
    setUnitAttempt((value) => value + 1)
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      data-testid="open-content-dialog"
      // 浏览器把 Escape 变成 `cancel`：阻止它自己关（打开状态归 React），走同一个关闭路径。
      onCancel={(event) => {
        event.preventDefault()
        requestClose()
      }}
      // 点遮罩时 `event.target` 就是 dialog 自己（`::backdrop` 不是元素）。
      onClick={(event) => {
        if (event.target === event.currentTarget) requestClose()
      }}
      className="motion-dialog-enter m-auto flex max-h-dvh w-full max-w-md flex-col overflow-hidden rounded-panel border border-[var(--border)] bg-[var(--panel-bg)] p-0 text-[var(--foreground)] shadow-panel backdrop:bg-[var(--ink)]/40"
    >
        <div className="flex shrink-0 items-center gap-2 border-b border-[var(--border)] px-4 py-2">
          {unitStep ? (
            <button
              type="button"
              onClick={() => {
                setStepDir('back')
                setUnitStep(null)
              }}
              className="flex h-6 items-center gap-1 rounded-control px-1 text-xs text-[var(--secondary)] hover:bg-[var(--state-hover)]"
            >
              <ArrowLeft aria-hidden="true" className="h-4 w-4" />
              返回
            </button>
          ) : null}
          <h2 id={titleId} className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">
            {unitStep ? documentLabel(unitStep.document) : '打开内容'}
          </h2>
          <button
            type="button"
            aria-label="关闭"
            onClick={requestClose}
            className="flex h-6 w-6 shrink-0 items-center justify-center rounded-control text-[var(--secondary)] hover:bg-[var(--state-hover)]"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          <div
            key={unitStep ? `unit-${unitStep.document.id}` : 'root'}
            className={
              stepDir === 'forward'
                ? 'motion-step-forward'
                : stepDir === 'back'
                  ? 'motion-step-back'
                  : undefined
            }
          >
          {unitStep ? (
            <ResourceList
              testId="open-content-units"
              description="选择要打开的学习单元"
              state={unitStep.units}
              emptyText="这份资料还没有学习单元。在学习地图里生成后再打开。"
              errorLabel="学习单元读取失败"
              onRetry={retryUnit}
              renderItem={(unit) => (
                <Row
                  key={unit.id}
                  testId={`open-content-unit-${unit.id}`}
                  label={unitLabel(unit)}
                  onClick={() => openUnit(unitStep.document, unit)}
                />
              )}
            />
          ) : (
            <div className="flex flex-col gap-4">
              <ResourceList
                testId="open-content-documents"
                label={contentKindLabel('document')}
                state={documents}
                emptyText="还没有资料。先在资料中心导入一份。"
                errorLabel="资料读取失败"
                onRetry={retryDocuments}
                renderItem={(document) => (
                  <Row
                    key={document.id}
                    testId={`open-content-document-${document.id}`}
                    label={documentLabel(document)}
                    hint="选择单元"
                    onClick={() => {
                      returnFocusTestId.current = `open-content-document-${document.id}`
                      setStepDir('forward')
                      setUnitStep({ document, units: { status: 'loading' } })
                    }}
                  />
                )}
              />
              <ResourceList
                testId="open-content-notes"
                label={contentKindLabel('note')}
                state={notes}
                emptyText="还没有笔记。笔记在笔记页创建。"
                errorLabel="笔记读取失败"
                onRetry={retryNotes}
                footer={
                  notes.status === 'ready' && notesOffset < notesTotal ? (
                    <div className="px-2 pt-1">
                      {moreNotes === 'error' ? (
                        <p
                          role="alert"
                          data-testid="open-content-notes-more-error"
                          className="mb-1 text-sm text-[var(--secondary)]"
                        >
                          加载更多失败：{moreNotesError}
                        </p>
                      ) : null}
                      {/*
                        读下一页时**不换元素**、只换文案：按钮被卸载会把焦点丢给
                        body，Escape/Tab 就收不到了。加载中重复点击由 `loadMoreNotes`
                        的守卫吞掉，所以不需要 disabled（disabled 也会丢焦点）。
                      */}
                      <button
                        type="button"
                        data-testid="open-content-notes-more"
                        aria-busy={moreNotes === 'loading'}
                        onClick={() => void loadMoreNotes()}
                        className="h-6 rounded-control px-2 text-xs font-semibold text-[var(--primary)] hover:bg-[var(--state-hover)]"
                      >
                        {moreNotes === 'loading'
                          ? '正在加载更多…'
                          : moreNotes === 'error'
                            ? '重试'
                            : `加载更多（已显示 ${notes.data.length} / 共 ${notesTotal}）`}
                      </button>
                    </div>
                  ) : null
                }
                renderItem={(note) => (
                  <Row
                    key={note.id}
                    testId={`open-content-note-${note.id}`}
                    label={noteLabel(note)}
                    onClick={() => openNote(note)}
                  />
                )}
              />
            </div>
          )}
          </div>
        </div>
    </dialog>
  )
}

interface RowProps {
  testId: string
  label: string
  hint?: string
  onClick: () => void
}

function Row({ testId, label, hint, onClick }: RowProps) {
  return (
    <button
      type="button"
      data-testid={testId}
      onClick={onClick}
      className="flex w-full items-center gap-2 rounded-card px-2 py-1.5 text-left text-sm text-[var(--foreground)] hover:bg-[var(--state-hover)]"
    >
      <span className="min-w-0 flex-1 break-words">{label}</span>
      {hint ? <span className="shrink-0 text-xs text-[var(--secondary)]">{hint}</span> : null}
    </button>
  )
}

interface ResourceListProps<T extends { id: string }> {
  testId: string
  /** 列表的分组名（`资料` / `笔记`）；第二步只有一份列表，改用一句说明。 */
  label?: string
  description?: string
  state: Loaded<T[]>
  emptyText: string
  errorLabel: string
  onRetry: () => void
  /** 列表尾部的分页入口；只在列表已读到内容时才有意义。 */
  footer?: ReactNode
  renderItem: (item: T) => ReactNode
}

/**
 * 一份列表的四种状态，四种都各自可读：
 * 加载中不是空、失败不是空、空态说明去哪儿创建（这里不创建）。
 */
function ResourceList<T extends { id: string }>({
  testId,
  label,
  description,
  state,
  emptyText,
  errorLabel,
  onRetry,
  footer,
  renderItem,
}: ResourceListProps<T>) {
  const heading = label ?? description

  return (
    <section aria-label={heading}>
      <h3 className="text-xs font-medium text-[var(--secondary)]">{heading}</h3>
      {state.status === 'loading' ? (
        <p role="status" data-testid={`${testId}-loading`} className="px-2 py-1 text-sm text-[var(--secondary)]">
          正在读取…
        </p>
      ) : null}
      {state.status === 'error' ? (
        <div role="alert" data-testid={`${testId}-error`} className="px-2 py-1">
          <p className="text-sm text-[var(--secondary)]">
            {errorLabel}：{state.message}
          </p>
          <button
            type="button"
            onClick={onRetry}
            className="mt-1 h-6 rounded-control px-2 text-xs font-semibold text-[var(--primary)] hover:bg-[var(--state-hover)]"
          >
            重试
          </button>
        </div>
      ) : null}
      {state.status === 'ready' && state.data.length === 0 ? (
        <p data-testid={`${testId}-empty`} className="px-2 py-1 text-sm text-[var(--secondary)]">
          {emptyText}
        </p>
      ) : null}
      {state.status === 'ready' && state.data.length > 0 ? (
        <>
          <ul data-testid={testId} className="mt-1 flex flex-col gap-0.5">
            {state.data.map((item) => (
              <li key={item.id}>{renderItem(item)}</li>
            ))}
          </ul>
          {footer ?? null}
        </>
      ) : null}
    </section>
  )
}
