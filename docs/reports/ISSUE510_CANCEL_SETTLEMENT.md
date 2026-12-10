# #510：取消或超时后，哪些写入还能生效？

回溯 [#510](https://github.com/RedpoQ/zhifan-learning/issues/510) 要求的方案比较；不是新协议。核对基线 `a12d78bf` (2026-12-10, WSL dev)。[#629](https://github.com/RedpoQ/zhifan-learning/pull/629) 已在 `9b174b45` 合入请求级标志方案；权威语义在 [IPC 协议 §4.5](../DESKTOP_IPC_PROTOCOL.md#45-cancel)。用户看不到成功和数据库没有提交是两件事。

## 入口与慢操作

统计方法：分别对 `5ea9f0d3`（#509 合入）和 `a12d78bf` 的 `backend/app/api/*.py` 读取顶层路由装饰器，按 POST/PUT/PATCH/DELETE 方法和路径去重。旧版 98 条（95 同步、3 异步）；本版 99 条（96 同步、3 异步），唯一新增 `POST /agent/runtime/retry`（路径不含统一 /api 前缀）。这不是 99 个长事务，也不是 99 个写入均有撤销保证。

| 有代表性的路径 | 可能在哪儿慢 | 对本票的意义 |
|---|---|---|
| 笔记更新 `api/notes.py` → `services/note_service.py:update_note` | 常规小写也可能被另一连接的 SQLite 写锁挡住。修订、关联和幂等回执在事务内 | 已真跑；不应只给看上去耗时的路由装检查点 |
| 资料上传、批量导入和重新处理（`api/documents.py:73,342,725`） | 文件复制、解析、按资料发布；慢请求不等于全程占有一个 SQLite 写事务 | 受保护连接只能约束各次尚未提交的库写。不能撤销文件副作用，不能撤销先提交的资料。未在本次逐入口做挂起实验 |
| 创建备份与在线恢复（`api/backups.py:33,48`） | 创建快照走 `storage/backup_repository.py:copy_database` 的 SQLite backup；在线恢复入口直接拒绝 | 备份副本不是受保护连接普通 COMMIT；拒绝入口也不能算长写事务 |
| 模型列表、连接测试（`api/desktop_config.py:176,197`） | 异步探测的主要等待不是业务库的 COMMIT | 停止库写不能撤回已发出的外部请求；本票不动 Provider，亦不据此推断所有模型入口是否写日志 |

只有给定数据、竞争者与测量边界才能报长事务数量。本次证实的锁等待路由为笔记更新 1 条，非“只有 1 条可能慢”。其余未逐路由做时延画像。不应用 HTTP 方法或 sync/async 修饰词推算事务时长。覆盖准则是**是否经该 IPC 请求作用域内的受保护 SQLite 提交**，而不是逐路由猜时长。

## 从调用到落盘的检查点

| 时点 | 事实与所有者 | 取消能做到什么 |
|---|---|---|
| 宿主尚未送出请求 | `desktop/internal/ipc/bridge.go:235–259,315–338` 按关联 ID 认领或记住早到取消 | 可不送 call；不意味着在途 call 也未执行 |
| 在途请求，宿主首次完成 | 同一文件 `261–279,322–329`；取消或超时先竞争本地终态，再排队通知 worker | “已停止等待”不是 worker 已收到；不对 pipe/调度窗口承诺一个固定毫秒上限 |
| worker 接到 call、cancel 或自身 deadline | `backend/app/ipc_worker.py:292–325,347–358,445–447`；按请求创建、绑定 scope；取消/超时先置位后给出 worker 的终态 | 不需要杀死同步线程；没有提前收到撤销的请求仍可能成功提交 |
| 执行 SQL、竞争写锁、尚未结算 | `backend/app/storage/database.py:298–316` 建立带 busy timeout 的受保护写连接；同步处理可继续运行 | 不是硬中断 SQL 或文件操作。待该事务走到下一次提交检查，再判定 |
| 显式 commit／正常退出 with connection | `backend/app/storage/write_scope.py:91–104,124–153` 核对 scope 与本事务未结算行，拒绝已放弃的写。异常退出由连接/事务回滚 | 检查已看见取消即拒绝；显式 commit 抛出，由调用方的事务/连接清理；上下文出口自身处理回滚。不能宣称 Python 检查与底层 SQLite COMMIT 是单一原子操作 |
| 提交已落盘或新请求重试 | 同文件 `128–153`，IPC 协议 §4.5 | 保留已落盘事实；有业务幂等键则重放，不带幂等键的路由不可盲目重试。一次请求有多次提交时逐事务判断，不回滚先前阶段 |

## 三个备选的最小版本

1. **转 async。** 最小实验是改一条路由，把阻塞数据库调用放在线程执行，比较 cancel 时的真实落盘。仅换 async 签名不能中断同步 sqlite3；若改为可取消的驱动，还要重审连接线程归属、事务和失败清理。没有为解决此票改写 95 条入口的依据。
2. **请求级放弃标志（保留现状）。** 只在 worker 绑定与置位，在受保护连接的提交出口检查；领域服务仍拥有事务/幂等。对原笔记反例是足够小而且实测有效的修复。回归面是所有经该连接的写事务（含已提交后再读、只读、无 scope）；不覆盖跨进程、裸线程、文件或外部请求。
3. **只改传输语义。** 最小版本是客户端说“已停止等待，结果未知”，以后读回业务事实；或者等 worker 返回结算回执再报告结果。前者对宿主窗口诚实但不会阻止原反例的写入；后者增加等待时间，进程退出时仍可能得不到答案。无需新调度器；也不建议为此引入第二个状态所有者或补偿已提交的事实。

## 证据与不作的承诺

在上述基线执行 `backend/tests/test_ipc_cancelled_write.py` 的真实 worker/临时 SQLite 测试及 `test_write_scope.py`、`test_ipc_worker.py` 中的定向测试：竞争锁、收到 499 或 IPC_TIMEOUT 后释放、原修订和回执不增长、重试只写一次、已经提交的保留，以及回答与置位的顺序都有各自断言。复现命令（从 backend 运行）：

```bash
python -m pytest tests/test_ipc_cancelled_write.py tests/test_write_scope.py tests/test_ipc_worker.py \
  -k 'cancel or timeout or abandoned or scope or killed_worker'
```

真实平台本轮是 WSL Python worker，不是 Windows 页面点击；未对每条路由注入长事务、未测 MyGo 通知延迟、未验证任何真实 Provider。桌面返回值不能当数据库收据。这些边界不因给 issue 补交方案而改变。
