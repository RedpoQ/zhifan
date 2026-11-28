# Windows DSH 分发与 Native 迁移

[#204](https://github.com/RedpoQ/zhifan-learning/issues/204) 交付随包启动的 DSH `0.2.1-rc.5` 与 Node `24.14.1`。Windows 打包脚本接收 `-DshRuntimeRoot`，校验 Node x64 SHA256 和 DSH 版本，复制运行时目录及许可证。产品启动时用包内绝对路径运行版本、模块名册及配置探测。

## 便携包验收

候选 `b0d3eff90821966e4c8ba61a0a88931452ea30a1`，ZIP 为 672,377,679 字节，SHA256 为 `7df3e4ebb9eb3cf5d36bd379cc71fe31d7f36e2e5c847db690d3a974ea5805a6`。

在 Windows 解压到独立目录，清除 `ZHIFAN_DSH_BIN` 和 `ZHIFAN_AGENT_RUNTIME`，将 PATH 限为系统目录。用桌面应用验证默认装配及窗口和 worker 退出。用包内 IPC 入口、本地 fake Provider 和合成 SQLite 验证资料单元读取、工件创建、笔记确认、取消、唯一终态和运行目录清理。

## 删除重复实现

[#206](https://github.com/RedpoQ/zhifan-learning/issues/206) 移除 Native Agent 循环及 `activate_skill`。DSH 执行循环与 `skill` 负责运行时教学能力。知返后端继续维护教学路线与正文、工具授权、领域事务及产品 run 终态。旧 Native run 的记录和事件仍可读。

OpenCode Go 会话 ID 继续绑定产品对话。锁定版 DSH 从 SDK 会话 ID 生成 `opencode.ai` 的请求头，子域的请求头继续由产品显式设置。真实 DSH 加回环 fake Provider 已验证主域、子域和无关地址的请求头。
