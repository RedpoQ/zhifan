# Zhifan Learning Model v1

> Status: **Canonical semantics; adaptive-teaching technical principles ratified on 2026-12-08.** Items explicitly left open below are not ratified mechanisms or evidence of implementation.
>
> This document defines the canonical learning-model semantics for Zhifan. It does **not** claim that the model is a scientific theory of cognition, and it does not imply that the current code already implements the model.

## 1. Purpose

Zhifan is not trying to infer a complete psychological model of the learner. The learning engine exists to answer a narrower product question:

> Given the learner's goal, the evidence currently available, and real-world constraints, what is the most valuable next learning action, and what evidence would justify that choice?

The user-facing learning loop remains:

```text
组织 → 理解 → 训练 → 复习
```

For formal, objective-bound learning work, the Learning Alignment Loop is below. Ordinary teaching need not enter this loop to begin or continue:

```text
Goal
→ Objective Model
→ Activity / Observed Performance
→ Evidence Ledger
→ Evidence Interpretation
→ Warranted Claim Profile
→ Decision Analysis
→ Policy
→ Learning Action
→ New Activity / New Performance
↺
```

## 2. Source-of-truth model

### 2.1 Facts

The system may persist facts such as:

- Goal and explicit constraints supplied by the user;
- versioned Objective Model;
- Activity and Action History;
- Observed Performance;
- Evidence Ledger;
- historical Policy decisions and their stated reasons.

### 2.2 Derived views

The following are interpretations, not independent truth sources:

- Warranted Claim Profile;
- decision-relevant uncertainty;
- verification claims such as Verified / Stable / Transfer Verified;
- current recommendations and priorities.

They must remain recomputable as evidence, criteria, or policy improve.

### 2.3 Core invariant

> **Historical evidence is preserved; current interpretation is revisable.**

A past failure and a current supported capability can both be true. The system must not erase old evidence to make the current state look cleaner.

## 3. Activity, performance, evidence, and verified progress

```text
Activity ≠ Evidence ≠ Verified Progress
```

Examples:

- watched a video / read a chapter / opened a page → Activity;
- produced an answer, solution, program, explanation, or other competence-relevant performance → may become Evidence;
- satisfied a claim-specific verification criterion with appropriate independence, novelty, coverage, delay, or transfer → can support a stronger Verification Claim.

Passive activity may influence context or decide what is worth checking, but it does not by itself prove competence.

## 4. Goal and Objective Model

### 4.1 Goal

A Goal represents the outcome the user is trying to achieve, including relevant constraints such as deadline, scope, mode, and available resources.

Exam Mode and Mastery Mode share the same evidence history and objective structure. They differ in teaching priorities and horizon, not in the criteria already sealed for a verification.

### 4.2 Learning Objective

A Learning Objective is the smallest decision-relevant capability target for which success, failure, or uncertainty may change the next learning action.

Recommended operational shape:

```text
Action × Content × Condition × Criterion
```

Objective granularity is not assumed to be permanent truth.

### 4.3 Progressive Objective Discovery

Start coarse. Split or merge Objectives only when doing so changes at least one of:

- Evidence interpretation;
- Verification criterion;
- next Learning Action.

Objective and prerequisite structure must be versioned and revisable. A prerequisite edge is a model hypothesis about learning structure, not an immutable psychological fact.

## 5. Evidence Ledger

The Evidence Ledger is the canonical history used for competence inference.

A generic Evidence record should preserve the dimensions needed to reinterpret it later, for example:

```text
objective
source / provenance
timestamp
instrument / task
observed performance
scorer
assistance / hint level
attempt history
novelty / familiarity
delay
transfer distance
construct coverage
attribution
```

These dimensions are not additive weights. Zhifan v1 must not reduce them to a universal `evidence_score`.

### Evidence interpretation examples

- hinted success ≠ independent success;
- recognition ≠ free recall;
- familiar-item success ≠ novel application;
- one composite-task failure ≠ failure of every dependency;
- missing evidence ≠ negative evidence.
- a correct choice alone does not establish independent understanding: guessing, recognition and recent imitation are alternative explanations;
- an incorrect or unknown response does not identify its cause; a skipped activity is neither a failed answer nor a successful verification;
- self-reported confidence, preference and background are contextual observations, not competence claims; they may help choose a follow-up but do not upgrade the evidence by themselves;
- independent explanation, recall, prediction, reasoning, practice and transfer can all provide objective-aligned evidence under stated conditions; permitted reference resources need not invalidate independence if the targeted cognitive work is the learner's.

## 6. Policy-neutral Evidence Interpretation

Evidence Interpretation answers:

> Based on the Objective contract and currently available Evidence, what capability claims are warranted?

It must not use deadline, exam weight, available time, or user preference to rewrite competence claims.

Its primary output is the **Warranted Claim Profile**:

### Supported

Current Evidence supports a bounded capability claim under stated conditions.

### Contested

Relevant Evidence conflicts with or destabilizes a claim. Contested does not mean incapable.

### Relevant Unobserved

The Objective contract contains a dimension that is not yet observed and may matter to later decisions or stronger claims. Unobserved does not mean failed.

Evidence limitations such as assistance, familiarity, provenance, or ambiguous attribution should narrow the claim itself rather than appear only as a warning footnote.

## 7. Decision Analysis

Decision Analysis is goal-aware. It combines:

- Warranted Claim Profile;
- Goal / mode / deadline;
- Objective structure and importance;
- current runtime constraints;
- Action History and prior intervention outcomes.

It asks:

> Which remaining uncertainties would actually cause different reasonable actions?

Only those uncertainties are decision-relevant.

Additional measurement is not justified merely because the learner model could become more detailed. A local knowledge gap need not be resolved immediately: compare remediation, development, maintenance, continuation and deferral against the overall goal, time and learner's expressed willingness. Respect a request to stop or skip; do not infer disengagement solely from a short response. Keep unresolved claims bounded rather than lowering the verification criterion.

## 8. Minimum Evidence Sync

Minimum Evidence Sync (MES) is a **decision-sufficiency principle**, not a mastery-certification rule.

```text
Existing reliable evidence sufficient?
→ use it, 0 probe

Natural competence-relevant performance already exists?
→ reuse it

Remaining uncertainty would change the next action?
→ choose the lowest-cost useful probe

Action is stable?
→ stop measuring

Still ambiguous after lightweight probing?
→ preserve uncertainty and choose a low-risk, reversible action
```

A probe is not synonymous with a quiz. It is any deliberately elicited performance used to distinguish decision-relevant hypotheses.

A useful probe should balance:

```text
Decision Information
+ Learning Value
- User Burden
- Construct Contamination
```

The previously discussed 0/1/2-probe pattern remains a **product hypothesis / UX budget**, not a universal scientific guarantee.

## 9. Formal Verification

MES and Formal Verification serve different purposes.

- MES asks: **What should we do next?**
- Formal Verification asks: **Is there enough evidence to support a stronger capability claim?**

Unified claim semantics may include:

- **Verified** — sufficiently strong, aligned, independent evidence supports the Objective claim;
- **Stable** — Verified plus meaningful delayed evidence;
- **Transfer Verified** — Verified plus evidence under pre-defined transfer conditions.

These are derived claims, not permanent facts. Historical verification events can be retained for audit, while current claims remain recomputable.

The criterion is Objective / Construct / Domain specific. Zhifan v1 must not use a universal rule such as “three correct answers = Verified.”

## 10. Construct and Domain architecture

Zhifan v1 uses a Hybrid Evidence Adapter architecture:

```text
Learning Objective
→ small Construct Contract layer
→ Domain-specific realization
→ Objective-specific criterion
→ Evidence Instrument
→ Observed Performance
→ Evidence Ledger
```

The Construct layer exists to reuse evidence semantics; it does not claim that cognition is domain-free.

### V1 starting Construct families

1. Retrieval / Access
2. Comprehension & Discrimination
3. Procedural Execution
4. Application / Integrated Problem Solving
5. Production / Construction
6. Argumentation / Evaluation

These six families are a **starting taxonomy**, not a permanent ontology.

Transfer is primarily an evidence condition/distance, not a universal Construct score. Explanation and debugging are usually operations or composite performances unless the Objective itself explicitly targets them.

### Multi-construct attribution

For a composite task requiring A + B + C:

- success can support integrated performance;
- component claims update only when the task/process directly exposes the component;
- failure does not automatically mark A, B, and C as failed;
- ambiguous failure remains `attribution = uncertain`;
- use a targeted probe only if distinguishing the cause would change the next action.

## 11. Policy Contract

Formal Policy exists to choose an action with the highest defensible **marginal goal value** within its explicit Goal/Objective scope. It does not select the next move of ordinary teaching. The current bounded implementation and its freeze are defined by the [Deterministic Policy Contract](DETERMINISTIC_POLICY_CONTRACT.md).

It does not optimize a mastery percentage, question count, session duration, or engagement.

### 11.1 Inputs

- Goal Context;
- Objective Context / structure;
- Warranted Claim Profiles;
- decision-relevant uncertainty;
- Action History / intervention outcomes;
- current constraints.

### 11.2 Decision unit

Policy compares current **Objective × Candidate Action** opportunities, not a permanent Objective priority score.

Priority is contextual:

```text
Priority(Objective, now)
```

not:

```text
Objective.priority = 87
```

### 11.3 Allocation and intervention are separate

**Allocation decisions**

- SELECT objective;
- SWITCH objective;
- DEFER;
- STOP.

**Intervention families**

- BUILD — establish, repair, scaffold, or practice the capability;
- DIAGNOSE — acquire minimum evidence when different explanations imply different actions;
- VERIFY — test a stronger claim;
- MAINTAIN — delayed retrieval, spaced practice, or re-verification.

`ADVANCE` is not an intervention family; it is an allocation outcome.

### 11.4 Marginal action value

V1 does not compute a fake precise utility number. Candidate actions are compared using transparent qualitative reasons such as:

- Goal relevance;
- structural leverage / prerequisite blocking;
- current progress opportunity;
- urgency / deadline;
- decision information value;
- expected learning value;
- action cost and opportunity cost;
- wrong-action risk;
- reversibility;
- current feasibility.

High / Medium / Low reasoning bands are sufficient for v1 when needed.

### 11.5 Policy guardrails

- **Priority ≠ weakness.**
- **No measurement without decision value.**
- Higher wrong-decision cost requires stronger evidence.
- Review “due” increases candidate value; it does not command execution.
- Repeated non-response to the same intervention family must cause the policy hypothesis to be reconsidered.
- Goal-relevant but persistently unobserved Objectives cannot be ignored forever; bounded exploration is allowed when it can improve future allocation.
- When value is similar, prefer lower-cost, reversible actions that also produce useful evidence.
- STOP / DEFER are valid outcomes.
- New Evidence always permits replanning.

## 12. Exam Mode and Mastery Mode

They share:

- Objective Model;
- Evidence Ledger;
- Warranted Claims;
- Action History.

They differ in teaching priorities, planning horizon and the performance worth sampling. A mode change does not weaken a sealed verification criterion or activate the mode as an input to the current formal Policy.

### Exam Mode tends to emphasize

- deadline;
- exam relevance and expected score contribution;
- exam-like performance;
- score return per unit time;
- rational omission of low-yield content when necessary.

### Mastery Mode tends to emphasize

- prerequisite and structural leverage;
- delayed retention;
- future reuse;
- broader generalization / transfer;
- long-term rebuilding and maintenance.

The mode may change what action is worthwhile; it must not rewrite Evidence.

## 13. LLM, algorithms, and Agent

The learner controls direction, help, skipping and stopping. The LLM chooses and adapts ordinary teaching moves within the active request: explain, ask, change method, return to the main thread, or end without a follow-up. Deterministic services own valid learning facts, formal interpretation and scheduling. A formal Policy abstention does not stop teaching; a coach suggestion does not replace a sealed formal decision. Execution boundaries are in the [Architecture Contract](ARCHITECTURE_CONTRACT.md).

### LLM may

- extract candidate Objectives;
- propose Construct / prerequisite mappings;
- draft probes, variants, explanations, and rubrics;
- score or analyze open responses under explicit constraints;
- generate misconception hypotheses.

### LLM must not

- directly write learner-state truth;
- directly declare permanent mastery;
- own or silently replace a formal Policy decision;
- turn an unsupported hypothesis into a persistent fact.

### Algorithms own

- evidence semantics;
- recomputable claim evaluation;
- stopping and eligibility rules inside explicitly defined formal protocols, not when a coach must ask another question;
- scheduling / spacing rules;
- validity of formal prerequisite constraints;
- selection inside the current formal Policy contract.

### Agent owns

- natural-language coordination;
- goal / constraint capture;
- explanation of decisions;
- orchestration across tools.

### 13.1 Longitudinal teaching adaptation (product semantics, 2026-12-08)

The coaching behavior in [PRD](PRD.md) §3.5 uses current context and relevant authorized history. Distinguish:

- learner-provided background, domain familiarity, constraints and preferences;
- observed activities, original outputs, assistance conditions and formal Evidence;
- revisable diagnostic hypotheses and candidate teaching-method interpretations.

Past teaching experiences can inform which analogy, representation, difficulty or assistance may be useful next. A preference for diagrams is not evidence of a fixed learning style, and a single successful lesson does not establish that the method caused improvement. Knowledge in one domain may be used as a bridge to another, but it is not verification of competence in the target domain or of general cognitive improvement. Assistance is task-dependent, not a monotonic function of user tenure. The user can correct interpretations; old failures and newer supported performances may coexist.

Preserve recorded learning facts at their legitimate write boundary. Summarization, retrieval and optional longitudinal consolidation cannot silently change Evidence, Claim criteria, review history or scheduling truth. Only use authorized context. Simulated or deliberately scripted answers used to evaluate the product are not authentic learner Evidence.

Keep three kinds of continuity separate: restoring the current workspace, recovering the recorded learning history, and adapting teaching from relevant experience. Use recorded state for deterministic restoration; do not rely on the conversation window or a summary to tell whether a submission happened. When teaching experience is worth retaining, preserve its task, conditions and basis; keep interpretations revisable. Record facts at the time of action, organize useful information at meaningful checkpoints, and rederive transient judgments when needed.

Relevant background reuse must be authorized, visible, correctable and revocable. Permission to reuse a specific background fact is not permission to read its source thread. A recalled summary, including M1 output, is neither new Evidence nor proof of a current obligation. Dialogue claims and summaries cannot override current source state. The scope and lifecycle of optional background reuse remain open; this distinction does not authorize cross-thread access, a new profile store or background consolidation.

## 14. Evidence discipline

Every learning-model rule should be labeled internally as one of:

- **Research-backed** — supported by stable learning-science or measurement evidence;
- **Domain-dependent** — supported direction, but task/domain conditions matter;
- **Engineering heuristic** — chosen for a simple, reversible v1 implementation;
- **Zhifan empirical** — supported or rejected by Zhifan's own longitudinal data.

Product feedback is not automatically learner Evidence. “This recommendation was annoying” is Policy/UX feedback; delayed novel-task performance is stronger evidence about learning effectiveness.

十二项教学原则到学习困难解释、最小观察/帮助、可推翻结果及与现行规则冲突的研究配套材料见 [LEARNING_PRINCIPLES_AND_DIFFICULTIES.md](architecture/LEARNING_PRINCIPLES_AND_DIFFICULTIES.md)（`DRAFT`，不更改本模型定义）。

## 15. Anchor research sources

These sources constrain the model; they do not directly prove that the full Zhifan architecture is optimal.

- ETS Evidence-Centered Design: https://www.ets.org/research/policy_research_reports/publications/report/2003/hsgs.html
- National Academies, *Knowing What Students Know*: https://www.nationalacademies.org/read/10019/chapter/4
- AERA/APA/NCME Testing Standards: https://ncme.org/resources/books/testing-standards/
- KLI Framework: https://onlinelibrary.wiley.com/doi/10.1111/j.1551-6709.2012.01245.x
- CMU DataLab Knowledge Components: https://www.cmu.edu/datalab/getting-started/key-concepts.html
- Retrieval-practice meta-analysis entry: https://pubmed.ncbi.nlm.nih.gov/25150680/
- Transfer taxonomy: https://pubmed.ncbi.nlm.nih.gov/12081085/

## 16. Design Freeze

### Frozen for the next validation cycle

- where formal verification is used: Goal → Objective → Evidence → Interpretation → Decision → formal Policy → Action → New Evidence; this is not a prerequisite to start ordinary learning;
- Evidence Ledger as competence-history source of truth;
- Activity ≠ Evidence;
- policy-neutral Evidence Interpretation;
- Goal changes decisions, not Evidence;
- MES separate from Formal Verification;
- Verification labels are recomputable claims;
- Allocation separate from Intervention;
- Policy compares Objective × Action opportunities;
- Priority ≠ Weakness;
- repeated ineffective intervention requires reconsideration;
- STOP / DEFER are valid;
- LLM does not own learner-state truth or formal Policy.

### Review and retention boundary

One original performance has one authoritative record. It may inform teaching, support a condition-specific interpretation, or be admitted as a scheduling input under separate rules. Correct, wrong, guessed, unknown, skipped, assisted and independent are not learner-state labels: distinguish observed result, learner report, delivery conditions and scorer abstention. Open output can guide teaching; uncalibrated model scoring does not grant formal mastery.

Retain FSRS as the scheduling mechanism. A scheduling rating is not a capability verdict, and reaching a stage-level release must not itself end long-term retention. Free exploration needs durable review without mandatory textbook binding or a verbatim verification criterion. This is a product requirement, not a claim that all current free-exploration paths support it. Validate rating mappings and possible self-assessed open-output review before changing them. Review-target identity and granularity are open: neither an entire StudyThread nor a new LearningAnchor is the default ruling.

### Explicitly not frozen

- heuristic ordering or weights;
- exact probe count;
- exact number of Construct families;
- Objective granularity;
- FSRS input mapping, target granularity and eligibility of self-assessed or open-output review;
- verification thresholds;
- UI / routes;
- statistical learner models;
- exact Exam/Mastery parameters.

### Reopen only when evidence justifies it

Examples:

- systematic false mastery;
- systematic false remediation;
- poor allocation despite correct Evidence interpretation;
- important domains cannot be represented;
- current semantics force repeated product contradictions;
- a simpler model produces equivalent or better decisions.

## 17. Implementation boundary

This document does not authorize immediate schema or code changes.

Before implementation, perform a read-only architecture audit of the current repository and classify existing concepts as:

```text
KEEP
ADAPT
NEW
REMOVE / DEPRECATE
```

Prefer the minimum migration that preserves working product behavior while aligning the new canonical model.
