---
name: zhifan-desktop-ui-motion
description: 知返桌面前端 UI/UX 与连续性动效规范。在修改 frontend/src/ 布局、弹窗、分段切换、标签页、划词工具条或动效样式时使用，约束克制桌面质感、性能红线与自检清单。
---

# 知返 Desktop UI/UX 与动效规范

正文唯一来源；与 `docs/UI_DESIGN_SPEC.md`、`docs/UX_BASELINE.md` 共同约束桌面工作台体感，不改变后端接口与学习域语义。

## 1. 动效标度（Tokens Only）

所有时长与曲线只在 `frontend/src/styles/tokens.css` 与 `frontend/src/lib/motion.ts` 定义，禁止在业务组件里散落一次性魔法数字：

- `--duration-micro`（`140ms` / `MOTION_DURATION_MICRO`）：高频微交互、划词浮条、分段滑块、标签补位。
- `--duration-panel`（`180ms` / `MOTION_DURATION_PANEL`）：弹窗、命令面板、侧栏/Agent 停靠区等容器切换。
- `--ease-desktop`（`cubic-bezier(0.22, 1, 0.36, 1)` / `MOTION_EASE_DESKTOP`）：克制 ease-out，桌面工作台禁用回弹或弹性过冲。
- 预制语义类在 `frontend/src/styles/globals.css`：`motion-dialog-enter`、`motion-popover-enter`、`motion-panel-enter-right`、`motion-step-forward`、`motion-step-back`、`motion-content-settle`。

## 2. 六条硬规范

1. **禁止 `transition-all` 与盲目重排动画**：交互态只过渡明确的合成属性（`transform`、`opacity`）或色值（`color`、`background-color`、`border-color`）。侧栏/主区避免无上限 `width` 重排动画，窗口缩放或半屏断点切换时静态豁免。
2. **拖拽跟手 0ms**：分隔条（`frontend/src/components/layout/PaneResizer.tsx`）拖拽期必须保持 0ms 响应，禁止对拖拽实时宽度套用过渡延迟。
3. **快速连按可中断**：经 `animateTransform`（`frontend/src/lib/motion.ts`）或 `useSlidingIndicator`（`frontend/src/lib/use-sliding-indicator.ts`）触发连续位移动画前先 `cancel()` 进行中的动画，不排队、不阻塞输入。
4. **减少动画偏好全覆盖**：所有 CSS 关键帧、Tailwind `animate-*` 与 WAAPI 动画都必须配合 `prefers-reduced-motion: reduce`（CSS 媒体查询 + `prefersReducedMotion()` 守卫），降级为静态呈现或瞬切。
5. **视口安全边界（含 760px 半屏）**：浮层与划词工具条（`SelectionToolbar.tsx`）必须经 `computeFloatingToolbarPosition` 夹取视口边距并支持上下自动翻转；半屏（`760px–1000px`）下顶栏优先保证标签与主导航可用空间。
6. **模态与面板焦点闭环**：`CommandPalette`、`Modal` 等打开时把焦点落入主输入框或首控件，关闭/卸载时若原焦点仍在文档中必须归还原触发元素；`Esc` 遵循单层关闭语义。

## 3. 提交前自检清单

- [ ] 无新增 `transition-all`，无散落 `duration-[...]` / `cubic-bezier(...)` 魔法数值。
- [ ] 所有动画覆盖 `prefers-reduced-motion: reduce` 与 `prefersReducedMotion()`。
- [ ] 已验证 760px（半屏）与 1200px+ 视口下无横向溢出、遮挡或浮层裁切。
- [ ] 定向单测 + `bash scripts/verify.sh changed --base origin/main` 全绿；若涉及启动/窗口/顶栏/工作台关键路径，补跑桌面回归场景（`verify-zhifan-desktop`）。
