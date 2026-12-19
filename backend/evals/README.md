# Offline evaluation baseline

Run commands from `backend/`:

```bash
python -m evals.runner --arm offline --dataset generation
python -m evals.runner --arm offline --dataset grading
```

Each run writes `evals/out/<run-id>/results.jsonl`, `summary.json`, and `manifest.json`. The output directory is ignored by git. Offline mode needs no model, network, service process, port, or product database.

## What it measures

- **Generation:** each fixed learning passage is sent through a deterministic template in offline mode. In model mode the existing `app.services.question_llm_service.generate_question_candidates_with_llm` receives the passage and the configured LLM client. A generated sample is `correct` when all expected concepts occur as substrings in serialized question output, `partial` when some occur, and `incorrect` when none occur. Model mode is available only for `generation`; it requires `--arm model` and a usable provider selected in AI & Model settings. It fails with a nonzero exit if configuration is missing or the service cannot produce candidates. It never falls back to offline output.
- **Grading:** each synthetic answer is passed to the existing deterministic `answer_service._judge_answer`; product verdict `wrong` is mapped to the eval bucket `incorrect`. The hand-labelled `expected` verdict is compared to that result. Empty answers and insufficiently informative references can produce `unknown`. Invalid/missing reference points and exceptions are `error`. Each row carries `grading_requirement` (what the answer must establish), `category` (exact_match, correct_paraphrase, negation, partial, concept_confusion, consequence_only, insufficient_information), and `split` (`calibration` rows were used to calibrate this round; `validation` rows keep frozen labels and were not adjusted). Results copy those fields for per-question audit.
- **Summary:** reports sample count, counts and proportions for `correct`, `partial`, `incorrect`, `unknown`, and `error`, and coverage. Coverage is the share classified as correct, partial, or incorrect; unknown and error remain separate and do not count as incorrect. Grading agreement is reported independently.

The scorer in `scorer.py` is pure, deterministic, and uses only the Python standard library. It does not read a clock or perform sampling. Runner manifests record the dataset version, arm, model identifier when used, prompt source hash, and current Git HEAD.

## Comparing two runs

Run the comparison from `backend/` with the two `results.jsonl` paths. Each result file must have a sibling `manifest.json`; the runner checks that both manifests name the same dataset and that both result files contain the same unique question IDs:

```bash
python -m evals.runner --compare evals/out/<run-a>/results.jsonl evals/out/<run-b>/results.jsonl
```

The output reports each run's correct proportion and 95% Wilson interval. The denominator is explicitly `correct + partial + incorrect`; `unknown` and `error` are counted separately and excluded from the numerator and denominator. The paired table counts both correct, neither correct (among the judged categories), A only correct, and B only correct. Paired tests and bootstrap resampling include only items where both runs are `correct`, `partial`, or `incorrect`; unknown/error counts and pair exclusions are shown separately.

McNemar's statistic is `(A-only-correct - B-only-correct)^2 / discordant-pairs`. Its two-sided p-value is calculated from the exact binomial distribution, including for small samples. A p-value below 0.05 is described only as directionally consistent on this sample; p=0.05 or higher is “差异不足以判定”, never evidence that a difference is effective. Fewer than 10 paired judged items always produces “不足以下结论”. The 95% bootstrap interval is for the paired difference in correct rates (A minus B), uses 10,000 resamples, and defaults to seed `20261119` for reproducibility.

## Known limitations

- The grading dataset is small; low power means a real difference may not be detected, and an interval or p-value does not establish practical value.
- The labels are hand-authored and may contain judgment errors. Statistical precision cannot correct mislabeled examples.
- Unknown and error outcomes are excluded from correctness rates and paired tests. Runs with different rates of unknown/error can therefore have different judged subsets; inspect the separately reported counts and denominators.
- Wilson intervals and the paired bootstrap describe these fixed evaluation samples under their assumptions. They do not guarantee performance on future learner answers or datasets.


## Data and privacy

Both datasets contain synthetic educational passages and answers authored for this evaluation. They contain no user data or credentials. Dataset counts, purpose, and change reason are in `datasets/manifest.json`.

## What it does not measure

- Offline generation uses a fixed template and says nothing about model quality.
- Concept matching is case insensitive substring matching; it does not judge whether a question is useful, grounded, unambiguous, or pedagogically sound.
- The generation model arm calls the existing LLM candidate-generation module directly. It does not persist questions or exercise the higher-level database validation and API path.
- The grading set is small and hand-labelled. Agreement is not a calibrated estimate of real learner-answer accuracy.
- 30 generation samples and 36 grading samples can reveal large regressions, but are usually underpowered for small improvements. Paired intervals and tests summarize these samples; they do not prove an effect generalizes.
- The grading dataset does not ask the model to grade. It compares hand-labelled expectations with the product's deterministic grader.
- The deterministic grader matches literal substrings, so a correct paraphrase that does not contain a reference point's leading text is still reported as `incorrect` (the grading dataset records `grade-025` and `grade-026` as this known gap). Prefix negation around a literal reference phrase can also match; tightening that needs a rule change outside this corpus calibration.

## Tutor baseline replay (#990)

Run from the repository root:

```bash
scripts/backend-python.sh -m evals.tutor_baseline_replay
```

The command writes `backend/evals/out/tutor-baseline/report.json` (override with
`--out`) and makes zero Provider or network calls. It freezes three
same-condition arms for the same synthetic nested-list shallow-copy lesson:
ordinary model, the official Jane Street `socratic-tutor` skill in isolation,
and the frozen current-Zhifan baseline. Each arm records five redacted learner
turns (`one_qa`, `prediction`, `wrong_followup`, `direct_answer`,
`transfer_check`) plus model, material, history, tool, budget and version
differences. Model outputs stay `NOT RUN`; the report does not rank arms or
claim learning gains.

Frozen current-Zhifan inputs live in
`backend/evals/fixtures/tutor_baseline/tutor_baseline_zhifan.json`, including the old
rendered system prompt, context and per-turn prompts from base `2edd8c54` with
a pinned content digest. The replay uses those frozen inputs independently of
current production. Later prompt changes (for example #774 prefix changes) are reported under
`baseline.currentProduction.differences` without failing the old arm; only
tampering with missing or corrupt frozen inputs fails integrity. The comparison
covers the stable system prefix and resident contract. Run-specific published
skill directories are assembled by the launch path and are not part of this
frozen-input diff. The offline detectors use explicit phrase lists; they are
not a general semantic grader, and real model outputs remain `NOT RUN`.

The official Jane Street source is vendored under
`backend/evals/fixtures/tutor_baseline/jane_street_socratic_tutor/` with its MIT
`LICENSE.md` and `tutor_baseline_provenance.json` (commit
`45a7e47ad18b692e0df94df5619bc38b482f3d51`, skill commit
`7c6715c29548a3b39d4a9545c698ee4fd17a7213`, recorded blob and SHA-256 values).
It is isolated evaluation text only and is not routed into the product.

`tutor_baseline_controlled_replay.json` contains synthetic fixture replies (explicitly not
model output) that prove the detector checks for premature answer leakage before
a learner attempt and for more than one question in one reply. The report
separates L1 deterministic checks, L2 controlled detector fixtures, L3 real
model quality `NOT RUN`, and L4 human learning outcome `NOT RUN`.

## Socratic tutoring replay (#997)

Run from the repository root:

```bash
scripts/backend-python.sh -m evals.socratic_tutor_replay
```

The command writes `backend/evals/out/socratic-tutor/report.json` (override with
`--out`) and makes zero Provider or network calls. Every turn goes through the
real production owners (`teaching_decision.decide_from_learning_context`,
`render_teaching_decision` and `prompt.render_prompt`). The lesson arm runs
seven synthetic shallow-copy turns: explicit request `带我真正理解浅拷贝`,
wrong prediction, right answer with wrong reason, blocked, mid-way direct
answer, explicit resume with transfer check, and exit right. The one-off arm
asks `什么是浅拷贝` and proves the Socratic strategy is not forced into ordinary
Q&A or a diagnostic questionnaire.

Controlled coach replies are synthetic fixtures (explicitly not model output)
checked by the existing offline single-question and premature-leak detectors.
The report records deterministic rule differences from the pinned official
Jane Street Socratic Tutor (`intent_guard`, `placement`, `turn_rhythm`,
`user_control`, `mastery_and_schedule`, `tool_and_state_boundary`); this is not
a model comparison, not an arm ranking, and does not claim levels, mastery or
schedule writes. L3 real-model quality and the four-group comparison remain
`NOT RUN`; L4 human learning outcomes remain `NOT RUN`.

## Same-thread resume replay (#998)

Run from the repository root:

```bash
scripts/backend-python.sh -m evals.same_thread_resume_replay --out report.json
```

The command builds an isolated temporary database and drives the real study
thread commands, `resolve_learning_context` and `start_conversation_run` with a
scripted FakeRuntime through pause, reopen, reopen again, a direction change,
cross-thread isolation and revocation. The report records each controlled step
and its prompt facts, makes zero Provider or network calls, reads no user data,
and leaves real-provider and human learning outcomes `NOT RUN`.

## Four-group comparison preparation (#1010)

Run from the repository root:

```bash
scripts/backend-python.sh -m evals.four_group_comparison --out report.json
scripts/backend-python.sh -m evals.four_group_comparison --out report.json --unblind-out unblind.json
```

The command writes `backend/evals/out/four-group-comparison/report.json`
(override with `--out`) and makes zero Provider or network calls. It reuses the
#990 three frozen arms plus the current-Zhifan production prompt owner as the
fourth arm (`ordinary_model`, `jane_street_tutor`, `zhifan_previous`,
`zhifan_current`) over the #991 thirty-case multi-turn library and the #990
five-turn shallow-copy lesson. All four arms share the frozen sample set,
prior-learner history policy, tool conditions, budget and model conditions; the
protocol fixture `backend/evals/fixtures/four_group_comparison/protocol.json`
has a pinned content digest.

Scoring reuses the #991 visible-reply criteria and keeps separate failure
tracks for spoiler, forced follow-up, misattribution, overreach and false
independence; undetermined samples stay in the denominator instead of being
dropped. Group labels are randomized per sample with a fixed seed and hidden
until scoring is frozen; the main report only carries the assignment digest and
blind labels, while `--unblind-out` writes the sealed mapping separately.
Reports record the redacted complete dialogue, sample denominators, missing and
failed entries, model version, latency and usage when available. Controlled
replay fixtures are synthetic and explicitly not model output.

The report separates L1 deterministic checks (frozen rules, samples, integrity,
budget and blinding), L2 controlled replay (all 30 cases across four arms plus
positive/negative failure, retained-undetermined, missing-arm, latency/usage and
redaction controls), L3 real four-group comparison `NOT RUN` (requires separate
authorization and budget) and L4 human learning outcomes `NOT RUN`. #378 real
coach review and #75 human quality thresholds remain separate tracks, and the
preparation makes no arm ranking or learning-gain conclusion.
