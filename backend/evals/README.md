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
