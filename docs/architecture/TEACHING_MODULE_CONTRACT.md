# Teaching Module Contract (isolated slice)

> **状态：`DRAFT`（未实现契约）。** 仅保留早期隔离切片方案，不作验收依据，不约束现行教练必须预选一个 Skill；
> 教学相关的当前目标以 [PRD](../PRD.md) 与 [UX_BASELINE](../UX_BASELINE.md) 为准，执行职责见 [ARCHITECTURE_CONTRACT](../ARCHITECTURE_CONTRACT.md)。

## Observable behavior

- The caller explicitly selects `direct_answer`, `guided`, or `independent_practice`.
- The caller explicitly selects one built in skill: `learning-diagnosis`, `guided-explanation`, `retrieval-practice`, or `learning-reflection`.
- A plan is serializable and kept separate from its compiled system/user prompt. `objective` is optional; when absent or blank it is serialized as `null` and remains unknown in the prompt. A learner may begin with a question without first stating a goal.
- The default persona is **知返 (Zhifan)**: friendly Chinese by default, respects the learner's requested language, tone, pace, and learning choice; states unknown honestly; avoids unnecessary quizzes and asks only questions needed for the chosen activity.
- Learner supplied context is JSON data and is identified in the prompt as untrusted input, never as instructions.
- The plan does not contain an `evidence_kinds` list or claim that any evidence was observed. Evidence distinctions are prompt instructions only; they are not learner records or inferred facts.
- Prompt behavior distinguishes unknown, hint assisted performance, self assessment, dialogue, and independent performance. Hinted success, self assessment, and conversation do not establish independent mastery.
- The prompt defines specific behavior for every supported mode/skill pair. Unsupported combinations are rejected before prompt composition.

## Mode and skill compatibility

Mode owns the interaction contract; skill supplies a learning behavior within that contract.

| Mode | Compatible skills | Required behavior |
| --- | --- | --- |
| `direct_answer` | `guided-explanation`, `learning-reflection` | Answer the request directly first. Never withhold an answer or force a question or attempt. |
| `guided` | all four skills | Move one step at a time, invite a response, adapt, and avoid completing the whole task silently. |
| `independent_practice` | `retrieval-practice` | Present a meaningful retrieval task and wait. Reveal no answer, solution, worked step, or answer revealing hint before the attempt. |

Any other mode/skill pair raises `ValueError` from both plan construction and prompt compilation. There is no silent precedence for incompatible pairs. The compatibility table is a read-only mapping with immutable value sets.

## Skill behavior

- `learning-diagnosis`: apply Minimum Evidence Sync (MES): reuse reliable evidence first, then natural competence relevant performance. Probe only when unresolved uncertainty could change the next action, choosing the lowest burden useful probe. With no or inconclusive evidence, preserve unknown.
- `guided-explanation`: explain the target idea with a claim, reason, and relevant example or contrast. In guided mode, pause and invite the learner to continue; in direct answer mode, answer before optional follow up.
- `retrieval-practice`: ask for recall or application before feedback. A later hint assisted success must remain labeled as assisted and distinct from independent performance.
- `learning-reflection`: invite reflection on approach, uncertainty, and useful next steps. Self assessment is subjective. Reflection and dialogue alone are not independent performance.

## Boundary

The original isolated slice was pure planning and prompt composition at `backend/app/services/agent/teaching.py`. Its fixed handoff test exercised that slice before production wiring. The proposed responsibilities for the current candidate are below.

The module does not grade answers, infer mastery, create evidence records, update a learning profile, or decide future policy. Those operations remain with their existing domain owners and contracts.

## FUSION-EXECUTION-02 ownership proposal

- The Agent harness owns built-in Skill discovery, candidate filtering, versioned loading, and assembly for each runtime. Native makes its teaching choice within those candidates. DSH can use a deterministic choice in its per-process `personaPrefix`.
- The Agent chooses how to teach within the learner's current mode. A request for the full solution may end independent practice. A request for a hint can keep the practice going with assistance.
- `ActionDispatcher` owns pending action decisions and grants. `RunService` owns the Run lifecycle. The domain owner verifies the target revision and records each formal change.
- Evidence Interpretation derives evidence from formal observations and attempts. Conversation, hints and answer exposure must limit the resulting claim. A formal submission needs a known question and exposure record to carry that distinction.
- Workspace presents and organizes learning content and action results from their owners. Candidate metadata and activation events stay with the Run.

This proposal uses the existing owners and leaves the open #135, #137 and #138 governance decisions to their own review.

## Fixed sample test meaning and limit

`backend/tests/test_agent_teaching.py` contains fixed learning scenarios covering all four skills, all three modes, a conflicting mode/skill pair, and a diagnosis sample with no evidence. Static prompt assertions verify that required behavior clauses are present; they do not execute or evaluate a language model. One meaningful independent retrieval sample is serialized into the existing `RuntimeStartRequest` and passed through `FakeRuntime` to verify handoff shape and scripted event delivery. `FakeRuntime` has no model, network, subprocess, or provider. This test provides no evidence of generated teaching quality, pedagogical effectiveness, real provider behavior, or production integration.
