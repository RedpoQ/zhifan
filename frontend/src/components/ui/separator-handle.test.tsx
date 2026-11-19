import { fireEvent, render, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SeparatorHandle, type SeparatorHandleProps } from '@/components/ui/separator-handle'
import { HIT_TARGET_Z_INDEX, POINTER_TARGET_MIN } from '@/lib/chrome/hit-target'
/**
 * 分隔线的无障碍名与键盘说明由调用方/prop 提供，这里是测试数据。
 * 语义断言（role / aria-value*）不依赖它们。
 */
const LABEL = '调整导航宽度'
const KEYBOARD_HINT = '方向键微调。'

/**
 * 分隔线原语的单测（`.logs/AUDIT_UX_20261112.md` F11）。
 *
 * 这里只测**原语自己承诺的东西**：指针位移怎么换算成比例、夹取区间由调用方决定、
 * 按键→动作映射、双击、按下即聚焦、命中外扩与层级常量。两个调用方（外壳
 * `PaneResizer` / 内容分屏 `SplitHandle`）的**场景语义**（步长、Home/End 做什么、
 * 复位值）分别由 `ChromeLayout.test.tsx`、`WorkspaceHost.test.tsx` 覆盖——那些断言
 * 一条都没改，是这次重构「行为等价」的证据。
 */

/** jsdom 没有 PointerEvent：用 MouseEvent 承载 clientX / clientY。 */
class TestPointerEvent extends MouseEvent {
  pointerId: number
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init)
    this.pointerId = init.pointerId ?? 1
  }
}

beforeEach(() => {
  vi.stubGlobal('PointerEvent', TestPointerEvent)
})

function handleSpy() {
  return {
    onChange: vi.fn(),
    onRelease: vi.fn(),
    onDoubleClick: vi.fn(),
    onHome: vi.fn(),
    onEnd: vi.fn(),
    onEnter: vi.fn(),
  }
}

function renderHandle(overrides: Partial<SeparatorHandleProps> = {}, spies = handleSpy()) {
  const props: SeparatorHandleProps = {
    label: '调整比例',
    orientation: 'vertical',
    ratio: 0.5,
    min: 0.1,
    max: 0.9,
    step: 0.05,
    resolveDragGeometry: () => ({ extent: 400, startRatio: 0.5 }),
    onChange: spies.onChange,
    onRelease: spies.onRelease,
    onDoubleClick: spies.onDoubleClick,
    onHome: spies.onHome,
    onEnd: spies.onEnd,
    onEnter: spies.onEnter,
    visualWidth: 7,
    description: '方向键微调。',
    testId: 'handle',
    hitTestId: 'handle-hit',
    ...overrides,
  }
  const view = render(<SeparatorHandle {...props} />)
  return { handle: within(view.container).getByTestId('handle'), spies, props }
}

describe('指针拖动', () => {
  it('把像素位移按采样到的跨度换算成比例增量，并夹到调用方给的区间', () => {
    const { handle, spies } = renderHandle()

    fireEvent.pointerDown(handle, { clientX: 100, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 200, pointerId: 1 })
    // 比例增量 = 位移 ÷ 跨度（400px），不是整屏宽度，也不是 px 累加。
    expect(spies.onChange).toHaveBeenLastCalledWith(0.75)

    fireEvent.pointerMove(handle, { clientX: 5000, pointerId: 1 })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.9)
    fireEvent.pointerMove(handle, { clientX: -5000, pointerId: 1 })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.1)
  })

  it('起点比例用调用方采样的值，而不是 ratio prop', () => {
    // 外壳折叠时的样子：渲染比例是 0，但起点是图标栏宽度换算出来的比例。
    const { handle, spies } = renderHandle({
      ratio: 0,
      resolveDragGeometry: () => ({ extent: 1000, startRatio: 0.048 }),
    })

    fireEvent.pointerDown(handle, { clientX: 0, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 200, pointerId: 1 })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.248)
  })

  it('松手调用 onRelease，之后指针移动不再改比例', () => {
    const { handle, spies } = renderHandle()

    fireEvent.pointerDown(handle, { clientX: 100, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 140, pointerId: 1 })
    expect(spies.onRelease).not.toHaveBeenCalled()

    fireEvent.pointerUp(handle, { clientX: 140, pointerId: 1 })
    expect(spies.onRelease).toHaveBeenCalledTimes(1)

    const calls = spies.onChange.mock.calls.length
    fireEvent.pointerMove(handle, { clientX: 300, pointerId: 1 })
    expect(spies.onChange).toHaveBeenCalledTimes(calls)
  })

  it('pointercancel 也结束拖动（松手语义只有一条路径）', () => {
    const { handle, spies } = renderHandle()

    fireEvent.pointerDown(handle, { clientX: 100, button: 0, pointerId: 1 })
    fireEvent.pointerCancel(handle, { clientX: 100, pointerId: 1 })
    expect(spies.onRelease).toHaveBeenCalledTimes(1)
  })

  it('提供 onDragPreview 时拖动只走预览，键盘才走 onChange（外壳拖动不写持久状态）', () => {
    const spies = handleSpy()
    const onDragPreview = vi.fn()
    const { handle } = renderHandle({ onDragPreview }, spies)

    fireEvent.pointerDown(handle, { clientX: 100, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 200, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 260, pointerId: 1 })
    expect(onDragPreview).toHaveBeenLastCalledWith(0.9)
    expect(spies.onChange).not.toHaveBeenCalled()

    fireEvent.pointerUp(handle, { clientX: 260, pointerId: 1 })
    expect(spies.onRelease).toHaveBeenCalledTimes(1)
    expect(spies.onChange).not.toHaveBeenCalled()

    // 键盘调整不经过预览，直接提交。
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.45)
    expect(onDragPreview).toHaveBeenCalledTimes(2)
  })

  it('提供 onCancel 时 pointercancel 走取消而不是提交，便不再拖动的后续移动', () => {
    const spies = handleSpy()
    const onCancel = vi.fn()
    const onDragPreview = vi.fn()
    const { handle } = renderHandle({ onCancel, onDragPreview }, spies)

    fireEvent.pointerDown(handle, { clientX: 100, button: 0, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 200, pointerId: 1 })
    fireEvent.pointerCancel(handle, { clientX: 200, pointerId: 1 })
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(spies.onRelease).not.toHaveBeenCalled()

    fireEvent.pointerMove(handle, { clientX: 300, pointerId: 1 })
    expect(onDragPreview).toHaveBeenCalledTimes(1)
  })

  it('键盘区间可以比拖动区间更窄（外壳：拖动可折叠，键盘不许停半展开）', () => {
    const spies = handleSpy()
    const { handle } = renderHandle(
      { ratio: 0.3, min: 0.03, max: 0.9, keyboardMin: 0.2, keyboardMax: 0.8, step: 0.1 },
      spies,
    )

    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.4)
    // 原语不持有 ratio：第二次按键仍以 prop 的 0.3 起算，步长 -0.1 = 0.2（keyboardMin）。
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.2)

    // 夹到 keyboardMin / keyboardMax，而不是拖动区间。
    const low = renderHandle({ ratio: 0.2, min: 0.03, max: 0.9, keyboardMin: 0.2, step: 0.1 }, spies)
    fireEvent.keyDown(low.handle, { key: 'ArrowLeft' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.2)

    const high = renderHandle({ ratio: 0.8, min: 0.03, max: 0.9, keyboardMax: 0.8, step: 0.1 }, spies)
    fireEvent.keyDown(high.handle, { key: 'ArrowRight' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.8)
  })

  it('只响应主键，且调用方说跨度测不到时不开始拖动', () => {
    const { handle, spies } = renderHandle()

    // 右键：不进入拖动状态。
    fireEvent.pointerDown(handle, { clientX: 100, button: 2, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 300, pointerId: 1 })
    expect(spies.onChange).not.toHaveBeenCalled()
    fireEvent.pointerUp(handle, { clientX: 300, pointerId: 1 })
    expect(spies.onRelease).not.toHaveBeenCalled()

    // 测不到跨度（jsdom 首帧、容器未布局）：返回 null = 本次按下不拖动。
    const second = renderHandle({ resolveDragGeometry: () => null }).handle
    fireEvent.pointerDown(second, { clientX: 100, button: 0, pointerId: 2 })
    fireEvent.pointerMove(second, { clientX: 300, pointerId: 2 })
    expect(spies.onChange).not.toHaveBeenCalled()
  })

  it('横线走 Y 轴：竖线忽略 Y 位移，横线忽略 X 位移', () => {
    const horizontalSpies = handleSpy()
    const { handle: horizontal } = renderHandle({ orientation: 'horizontal' }, horizontalSpies)

    fireEvent.pointerDown(horizontal, { clientX: 500, clientY: 100, button: 0, pointerId: 3 })
    fireEvent.pointerMove(horizontal, { clientX: 900, clientY: 100, pointerId: 3 })
    expect(horizontalSpies.onChange).toHaveBeenLastCalledWith(0.5)
    fireEvent.pointerMove(horizontal, { clientX: 500, clientY: 200, pointerId: 3 })
    expect(horizontalSpies.onChange).toHaveBeenLastCalledWith(0.75)
    fireEvent.pointerUp(horizontal, { clientX: 500, clientY: 200, pointerId: 3 })
  })

  it('按下即聚焦，并挡住拖动时的文本选中', () => {
    for (const orientation of ['vertical', 'horizontal'] as const) {
      const { handle } = renderHandle({ orientation })
      expect(document.activeElement).not.toBe(handle)
      // 返回值 false = 默认行为被 `preventDefault()` 挡掉了。
      expect(fireEvent.pointerDown(handle, { clientX: 0, clientY: 0, button: 0, pointerId: 4 })).toBe(false)
      expect(document.activeElement).toBe(handle)
      fireEvent.pointerUp(handle, { clientX: 0, clientY: 0, pointerId: 4 })
    }
  })
})

describe('键盘映射', () => {
  it('竖线用左右键，横线用上下键，步长来自 prop', () => {
    const vertical = handleSpy()
    const { handle: verticalHandle } = renderHandle({ ratio: 0.5, step: 0.05 }, vertical)
    fireEvent.keyDown(verticalHandle, { key: 'ArrowRight' })
    expect(vertical.onChange).toHaveBeenLastCalledWith(0.55)
    fireEvent.keyDown(verticalHandle, { key: 'ArrowLeft' })
    expect(vertical.onChange).toHaveBeenLastCalledWith(0.45)
    // 不同轴的箭头不参与：竖线不响应上下键。
    vertical.onChange.mockClear()
    fireEvent.keyDown(verticalHandle, { key: 'ArrowUp' })
    fireEvent.keyDown(verticalHandle, { key: 'ArrowDown' })
    expect(vertical.onChange).not.toHaveBeenCalled()

    const horizontal = handleSpy()
    const { handle: horizontalHandle } = renderHandle({ orientation: 'horizontal', step: 0.01 }, horizontal)
    fireEvent.keyDown(horizontalHandle, { key: 'ArrowDown' })
    expect(horizontal.onChange).toHaveBeenLastCalledWith(0.51)
    fireEvent.keyDown(horizontalHandle, { key: 'ArrowUp' })
    expect(horizontal.onChange).toHaveBeenLastCalledWith(0.49)
    horizontal.onChange.mockClear()
    fireEvent.keyDown(horizontalHandle, { key: 'ArrowLeft' })
    fireEvent.keyDown(horizontalHandle, { key: 'ArrowRight' })
    expect(horizontal.onChange).not.toHaveBeenCalled()
  })

  it('方向键步进也夹到调用方的区间', () => {
    const spies = handleSpy()
    const { handle } = renderHandle({ ratio: 0.9, step: 0.05 }, spies)
    fireEvent.keyDown(handle, { key: 'ArrowRight' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.9)
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(spies.onChange).toHaveBeenLastCalledWith(0.85)
  })

  it('Home / End / Enter / Space 只做调用方传进来的动作', () => {
    const { handle, spies } = renderHandle()

    expect(fireEvent.keyDown(handle, { key: 'Home' })).toBe(false)
    expect(spies.onHome).toHaveBeenCalledTimes(1)
    expect(fireEvent.keyDown(handle, { key: 'End' })).toBe(false)
    expect(spies.onEnd).toHaveBeenCalledTimes(1)
    expect(fireEvent.keyDown(handle, { key: 'Enter' })).toBe(false)
    expect(spies.onEnter).toHaveBeenCalledTimes(1)
    expect(fireEvent.keyDown(handle, { key: ' ' })).toBe(false)
    expect(spies.onEnter).toHaveBeenCalledTimes(2)
    // 语义回调不碰比例：原语不知道 Home/End 到底做什么。
    expect(spies.onChange).not.toHaveBeenCalled()
  })

  it('没传的键不响应、也不抢默认行为', () => {
    const noKeys = renderHandle({ onHome: undefined, onEnd: undefined, onEnter: undefined })

    expect(fireEvent.keyDown(noKeys.handle, { key: 'Home' })).toBe(true)
    expect(fireEvent.keyDown(noKeys.handle, { key: 'End' })).toBe(true)
    expect(fireEvent.keyDown(noKeys.handle, { key: 'Enter' })).toBe(true)
    expect(noKeys.spies.onHome).not.toHaveBeenCalled()
    expect(noKeys.spies.onEnd).not.toHaveBeenCalled()
    expect(noKeys.spies.onEnter).not.toHaveBeenCalled()
    expect(noKeys.spies.onChange).not.toHaveBeenCalled()
  })

  it('双击走自己的回调（复位值由调用方决定）', () => {
    const { handle, spies } = renderHandle()
    fireEvent.doubleClick(handle)
    expect(spies.onDoubleClick).toHaveBeenCalledTimes(1)
    expect(spies.onChange).not.toHaveBeenCalled()
  })
})

describe('可访问语义与命中区', () => {
  it('声明 separator 语义、当前比例与调用方给的区间', () => {
    const { handle } = renderHandle({ label: LABEL, ratio: 0.43, min: 0.1, max: 0.62 })
    expect(handle).toHaveAttribute('role', 'separator')
    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('aria-label', LABEL)
    expect(handle).toHaveAttribute('aria-valuenow', '43')
    expect(handle).toHaveAttribute('aria-valuemin', '10')
    expect(handle).toHaveAttribute('aria-valuemax', '62')
    expect(handle).toHaveAttribute('tabindex', '0')
    expect(handle).toHaveAttribute('aria-description', KEYBOARD_HINT)
  })

  it('aria-valuetext 只在调用方要求时出现', () => {
    const withoutValueText = renderHandle()
    expect(withoutValueText.handle).not.toHaveAttribute('aria-valuetext')
    const withValueText = renderHandle({ announcePercent: true, ratio: 0.43 })
    expect(withValueText.handle).toHaveAttribute('aria-valuetext', '43%')
  })

  it('aria-keyshortcuts 只列出真正响应的键', () => {
    const all = renderHandle()
    expect(all.handle).toHaveAttribute('aria-keyshortcuts', 'ArrowLeft ArrowRight Home End Enter')

    const arrowsOnly = renderHandle({ onHome: undefined, onEnd: undefined, onEnter: undefined })
    expect(arrowsOnly.handle).toHaveAttribute('aria-keyshortcuts', 'ArrowLeft ArrowRight')

    const horizontal = renderHandle({ orientation: 'horizontal' })
    expect(horizontal.handle).toHaveAttribute('aria-keyshortcuts', 'ArrowUp ArrowDown Home End Enter')
  })

  it('命中区用同一份规则外扩，并带显式层级', () => {
    const vertical = renderHandle({ visualWidth: 7 })
    const verticalHit = vertical.handle.querySelector('[data-testid="handle-hit"]') as HTMLElement
    expect(verticalHit).toHaveAttribute('aria-hidden', 'true')
    // 视觉 7px → 命中 12px，居中左右各外扩 2.5px（不参与布局）。
    expect(Number.parseFloat(verticalHit.style.width)).toBe(POINTER_TARGET_MIN)
    expect(verticalHit.style.transform).toBe('translateX(-50%)')
    expect(verticalHit.style.left).toBe('50%')
    // 层级不能省：命中块会压到相邻栏位的盒子里（UX 审查 D2）。
    expect(Number(verticalHit.style.zIndex)).toBe(HIT_TARGET_Z_INDEX)
    expect(Number(verticalHit.style.zIndex)).toBeGreaterThan(0)

    const horizontal = renderHandle({ visualWidth: 8, orientation: 'horizontal' })
    const horizontalHit = horizontal.handle.querySelector('[data-testid="handle-hit"]') as HTMLElement
    expect(Number.parseFloat(horizontalHit.style.height)).toBe(POINTER_TARGET_MIN)
    expect(horizontalHit.style.transform).toBe('translateY(-50%)')
    expect(Number(horizontalHit.style.zIndex)).toBe(HIT_TARGET_Z_INDEX)
    // 视觉宽度不变：命中区不占布局。
    expect(horizontalHit.style.width).toBe('')
  })
})
