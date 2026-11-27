# REVIEW POLICY V2 (Lightweight Vertical-Slice Policy)

> 状态：ACTIVE（轻量高吞吐模式，替代重型 V1 仪式）。
> 核心原则：**小步垂直切片 → 定向单测 + 静态架构门禁 (G1–G10) → 直接交付**。

## 1. 默认开发与验证闭环

```text
定位既有模块所有者 → 实现垂直切片 → 定向单测 + 静态门禁 (G1–G10) + lint/build → 直接交付
```

- **默认不要求五段式实机驱动脚本**：日常开发切片不强制走 `Launch → Doctor → Drive → Evidence → Cleanup` 报告；只有端到端交付或联调验证时按需运行真实服务自检。
- **默认不写形式化检查报告**：普通测试即可覆盖绝大多数业务逻辑；仅核心状态机或高风险并发修复在必要时补充属性/回归用例。

## 2. 审查策略（按需触发，默认不阻塞）

- **默认不派独立子代理审查**：由主代理完成编码、跑通定向测试与架构门禁后直接向用户交付，不按风险表或“治理元变更”强制触发只读审计子代理。
- **按需审查**：仅当用户明确要求“做一次独立审查”或主动启动 `.agents/skills/independent-review/SKILL.md` 时，才派只读 `reviewer` 对真实 `git diff` 做重点复核。

## 3. 架构约束

架构不变量、例外与债务只在 `docs/ARCHITECTURE_CONTRACT.md`；机检规则与基线只在 `docs/ARCHITECTURE_GATE.md`。审查与验证不另设架构规则。
