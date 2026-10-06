# AGENTS.md

## Product identity

知返 is a local-first personal active-learning workspace: 组织 → 理解 → 训练 → 复习.
AI is an optional enhancement. Do not expand the product into generic RAG chat, cloud collaboration, or a general-purpose agent platform without an explicit product decision.

## Canonical sources

Read only the canonical documents relevant to the current task.

| Need | Canonical source |
| --- | --- |
| Product identity and principles | `docs/PRODUCT_CHARTER.md` |
| Learning semantics; Evidence / Interpretation / Verification / Policy boundaries | `docs/LEARNING_MODEL_V1.md` |
| Requirements and flows | `docs/PRD.md` |
| Implemented capabilities, release boundary, known gaps | `docs/CURRENT_PRODUCT_SCOPE.md` |
| Product and technical decisions | `docs/DECISIONS.md` |
| Current phase and authorization boundary | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` |
| Validation requirements | `docs/TEST_GATE.md` |
| Git permissions and merge policy | `docs/GIT_WORKFLOW.md` |

## Truth and permissions

- Distinguish planned behavior from implemented facts. User-visible state must reflect persisted data or verifiable facts.
- Do not claim tests, builds, reviews, merges, or releases that were not performed.
- Do not overwrite unrelated user changes. Destructive Git or history operations require explicit authorization.
- Do not merge, publish, or start the next product phase when the user has reserved that decision.

Follow `docs/TEST_GATE.md` for validation and `docs/GIT_WORKFLOW.md` for Git operations.
