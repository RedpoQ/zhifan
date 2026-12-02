# F-D06 断点恢复：重启后从两个入口续学

关掉应用再打开，用户应该能从首页「接着上次继续」或线程列表回到同一条线程、同一份草稿、
同一版能力目标，而不是重新开始一份。

## Sub-features

- `F-D06-continue-card`：首页 `[data-testid="today-continue-list"]` 里出现该线程，点进去回到同一 `threadId`。
- `F-D06-list`：`全部记录` → `/threads` → `a[href="/threads/<id>"]` → 同一 `threadId`。
- `F-D06-draft`：草稿与坑点笔记正文恢复。
- `F-D06-objective`：无来源线程回到最后密封的能力目标版本与同一批 Attempt。
- `F-D06-no-duplicate`：恢复过程不新增线程、不新增单元。

## How to get to it (user POV)

- 写入一点内容（笔记/作答）→ 关闭应用 → 重新打开 → 首页「接着上次继续」。
- 或者用侧栏「导入或新建」进到学习线程列表，从列表里点回线程。

## Driving it with WebKitWebDriver

两个场景都包含重启：`material-journey` 第 9 步、`free-journey` 第 7 步。机制是 `restartApp()`：
删会话（驱动关闭应用）→ 在同一运行目录新建会话 → 新进程、同一数据根、同一份 SQLite。

结束状态：`api-thread.json` 与重启后重读的线程 id 一致；`note-restored-after-restart` 的 textarea `value`
包含原文本；`resumed-after-restart` 的能力目标版本与重启前相同、`objective-evidence-record` 仍是 2 条。

## Gotchas

- 不能用 URL 直接跳 `/threads/<id>` 冒充恢复；必须从继续卡片或列表点进去。
- 侧栏「开始新学习」去的是首页（`/`），不是线程列表；找列表要「全部记录」或「导入或新建」。
- 重启后立刻读侧栏可能还在加载；等目标元素出现，不要用固定 sleep。
