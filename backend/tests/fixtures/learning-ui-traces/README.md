# Learning UI trace fixtures

These JSON fixtures are **synthetic replay data** (`合成回放数据`). They are **not evaluation results**, not live model output and contain no learner data.

- `schema` is `learning_ui_trace_v1`.
- Every fixture declares `"synthetic": true`, `"notEvaluation": true` and a provenance line that says it is a synthetic replay fixture.
- `backend/tests/support/learning_ui_trace_replay.py` replays each fixture through the real read-only selection owner, the controlled HTML owner, artifact storage and activity/observation owners against an isolated temporary SQLite database.
- The eight declared scenarios are:
  1. `openui_param_activity`
  2. `openui_submit_activity`
  3. `html_circuit_activity`
  4. `renderer_fallback`
  5. `revision_mismatch`
  6. `activity_abandoned`
  7. `observation_write_failure`
  8. `recovery_after_failure`
- `expect` holds observable facts only. A replay checks them instead of treating a fixture as real model quality or learning effect evidence.
