---
name: 任务 / Epic
about: 知返的任务事实源。必须引用定义条目或 ADR；引用不到就是定义提议，不是任务。
title: ''
labels: ''
assignees: ''
---

## 依据（必填）

- **定义条目**：`DEF-__`（唯一来源：`docs/PRODUCT_DEFINITION.md`）
  或 **ADR**：`docs/decisions/ADR-____.md`
- **当前基线**：`main@________`（核对日期：____）

> 填不出 `DEF-__` 或 ADR 编号时，停止开任务：你手上是一个**产品定义提议**，先写 ADR（`docs/decisions/`）
> 或请产品负责人裁决，不要用 issue 改定义。

## 目标

- **Owner**：<负责交付的角色或人>

## 范围（做什么 / 不做什么）

## 验收条件

- [ ] 固定候选 SHA
- [ ] 可执行的验收步骤（L1 确定性 / L2 受控接线 / L3 真实模型 分别标注）
- [ ] 证据落点（测试名、报告路径或 UAT 记录）

## 依赖与风险

## 授权与预算

- 本 Issue 不授予实施、派工、付费调用、合并或发布权限；这些需负责人单独指令。
- Issue 记录目标与授权。执行状态在 Herdr task board，交付证据在 PR/CI；不要在本 Issue 重复维护 handoff 或台账。
- 领取、Owner、交接、blocked 恢复与关闭按 `docs/GIT_WORKFLOW.md`；Ready 不等于执行授权。
