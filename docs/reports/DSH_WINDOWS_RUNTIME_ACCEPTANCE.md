# Windows DSH 进程验收

[#202](https://github.com/RedpoQ/zhifan-learning/issues/202) 在 [#200](https://github.com/RedpoQ/zhifan-learning/issues/200) 的能力对齐候选上验证了 Windows 运行链路。测试使用合成 SQLite 数据和本机 fake Provider，预算为 0。

## 进程行为

- 以绝对路径启动的 Windows Node 仍需 `SystemRoot`。运行时只保留该系统变量和本 run 明确传入的环境。
- Windows 关闭顺序先关 stdin，等待 DSH 和 MCP 自行退出。未退出时按本进程 PID 终止子进程树。
- JSON-RPC stdout 仍按 UTF-8 读取。Windows stderr 中混用本地编码的诊断保留为文本，读取线程继续工作。
- Windows 的短暂目录锁会触发有限重试。清理范围为该 run 的运行时目录。

## 验证

Windows 使用 Node `24.14.1`、锁定版 DSH `0.2.1-rc.5` 和现有便携 Python。Windows 原生 `node-addon-require-builtin` 与 Koffi 组件取自同一 npm lock，核对 npm 完整性校验后放入隔离测试目录。

- 工件、笔记创建、笔记确认、拒绝、取消和修订冲突共 6 个场景通过。测试核对 SQLite 写入状态、终态和 per-run home 清理。
- 使用不会自行结束的合成父子进程执行 Windows 强制退出路径。父进程退出，子进程的 Windows 句柄报告退出。
- Linux DSH 与运行时装配定向门禁为 `163 passed`。

Windows 本地便携候选的启动与产品入口验证另行记录。继续保留 Native；Windows 运行验证使用显式配置的 DSH，默认分发包尚未包含该运行时。
