---
name: 任务 / Epic
about: 知返的任务事实源。产品定义变更引用 DEF 或 ADR；工程任务引用用户授权与现有合同。
title: ''
labels: ''
assignees: ''
---

## 依据（必填）

- **产品定义变更**：`DEF-__`（唯一来源：`docs/PRODUCT_DEFINITION.md`）或 ADR：`docs/decisions/ADR-____.md`。
- **工程任务**：用户授权的目标与相关既有合同；不要求为普通技术任务新写 ADR。
- **当前基线**：`main@________`（核对日期：____）

> 产品定义引用不到时，停止开任务：你手上是一个**产品定义提议**，先写 ADR（`docs/decisions/`）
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

- 记录用户授权的目标、范围、预算与风险边界。Issue 不扩大授权。自主分工与受限操作只按 `docs/GIT_WORKFLOW.md`。
- 执行状态在 Herdr task board，交付证据在 PR/CI；不要在本 Issue 重复维护 handoff 或台账。
- 领取、交接、恢复、关闭与受限操作只按 `docs/GIT_WORKFLOW.md`。
