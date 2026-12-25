PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  page_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  current_content_revision_id TEXT
);

CREATE TABLE IF NOT EXISTS pages (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  page_number INTEGER NOT NULL,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(document_id) REFERENCES documents(id),
  UNIQUE(document_id, page_number)
);

CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  page_start INTEGER NOT NULL,
  page_end INTEGER NOT NULL,
  section TEXT,
  content TEXT NOT NULL,
  token_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(document_id) REFERENCES documents(id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  chunk_id UNINDEXED,
  document_id UNINDEXED,
  content
);

CREATE TABLE IF NOT EXISTS wrong_questions (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  question TEXT NOT NULL,
  options_json TEXT NOT NULL,
  user_answer TEXT NOT NULL,
  correct_answer TEXT NOT NULL,
  explanation TEXT NOT NULL,
  source_ids_json TEXT NOT NULL,
  review_suggestion TEXT,
  related_points_json TEXT,
  created_at TEXT NOT NULL,
  review_count INTEGER NOT NULL DEFAULT 0,
  last_reviewed_at TEXT,
  FOREIGN KEY(document_id) REFERENCES documents(id)
);

CREATE INDEX IF NOT EXISTS idx_pages_document_id
ON pages(document_id);

CREATE INDEX IF NOT EXISTS idx_chunks_document_id
ON chunks(document_id);

CREATE INDEX IF NOT EXISTS idx_wrong_questions_document_id
ON wrong_questions(document_id);

CREATE TABLE IF NOT EXISTS learning_units (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  title TEXT NOT NULL,
  summary TEXT,
  key_points_json TEXT,
  difficulties_json TEXT,
  source_refs_json TEXT,
  content_revision_id TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(document_id) REFERENCES documents(id)
);

CREATE INDEX IF NOT EXISTS idx_learning_units_document_id
ON learning_units(document_id);

CREATE TABLE IF NOT EXISTS questions (
  id TEXT PRIMARY KEY,
  learning_unit_id TEXT NOT NULL,
  type TEXT NOT NULL,
  interaction_mode TEXT NOT NULL DEFAULT 'text',
  stem TEXT NOT NULL,
  answer TEXT NOT NULL,
  explanation TEXT,
  options_json TEXT NOT NULL DEFAULT '[]',
  correct_answers_json TEXT NOT NULL DEFAULT '[]',
  distractors_json TEXT NOT NULL DEFAULT '[]',
  evaluation_json TEXT NOT NULL DEFAULT '{}',
  source_refs_json TEXT,
  difficulty TEXT,
  instrument_snapshot_json TEXT,
  objective_version_id TEXT REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id)
);

CREATE INDEX IF NOT EXISTS idx_questions_learning_unit_id
ON questions(learning_unit_id);

CREATE TABLE IF NOT EXISTS answer_attempts (
  id TEXT PRIMARY KEY,
  question_id TEXT NOT NULL,
  interaction_mode TEXT NOT NULL DEFAULT 'text',
  user_answer TEXT NOT NULL,
  observation_context_json TEXT,
  answer_payload_json TEXT NOT NULL DEFAULT '{}',
  result TEXT NOT NULL,
  missing_points_json TEXT,
  error_reason TEXT,
  evaluation_json TEXT NOT NULL DEFAULT '{}',
  source_refs_json TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(question_id) REFERENCES questions(id)
);

CREATE INDEX IF NOT EXISTS idx_answer_attempts_question_id
ON answer_attempts(question_id);

-- User self-checks are subjective append-only facts, never system evaluations.
CREATE TABLE IF NOT EXISTS attempt_self_assessments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  attempt_id TEXT NOT NULL REFERENCES answer_attempts(id),
  self_assessment TEXT NOT NULL CHECK(self_assessment IN
    ('MATCHES_REFERENCE', 'PARTIALLY_MATCHES', 'DOES_NOT_MATCH', 'UNSURE')),
  self_checked_at TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  UNIQUE(attempt_id, idempotency_key)
);
CREATE TRIGGER IF NOT EXISTS self_assessments_no_replace BEFORE INSERT ON attempt_self_assessments
WHEN EXISTS (SELECT 1 FROM attempt_self_assessments
             WHERE id = NEW.id OR (attempt_id = NEW.attempt_id AND idempotency_key = NEW.idempotency_key))
BEGIN SELECT RAISE(ABORT, 'self assessment is append-only'); END;
CREATE TRIGGER IF NOT EXISTS self_assessments_no_update BEFORE UPDATE ON attempt_self_assessments
BEGIN SELECT RAISE(ABORT, 'self assessment is append-only'); END;
CREATE TRIGGER IF NOT EXISTS self_assessments_no_delete BEFORE DELETE ON attempt_self_assessments
BEGIN SELECT RAISE(ABORT, 'self assessment is append-only'); END;

-- Exact submission fingerprint prevents retries from creating duplicate Attempts.
CREATE TABLE IF NOT EXISTS recall_submissions (
  question_id TEXT NOT NULL REFERENCES questions(id),
  idempotency_key TEXT NOT NULL,
  request_fingerprint TEXT NOT NULL,
  attempt_id TEXT NOT NULL UNIQUE REFERENCES answer_attempts(id),
  review_task_id TEXT REFERENCES review_tasks(id),
  PRIMARY KEY(question_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS weakness_items (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  learning_unit_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  attempt_id TEXT NOT NULL,
  concept TEXT,
  missing_point TEXT,
  error_reason TEXT,
  source_refs_json TEXT,
  review_status TEXT NOT NULL DEFAULT 'pending',
  review_count INTEGER DEFAULT 0,
  last_reviewed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(document_id) REFERENCES documents(id),
  FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id),
  FOREIGN KEY(question_id) REFERENCES questions(id),
  FOREIGN KEY(attempt_id) REFERENCES answer_attempts(id)
);

CREATE INDEX IF NOT EXISTS idx_weakness_items_document_id
ON weakness_items(document_id);

CREATE INDEX IF NOT EXISTS idx_weakness_items_learning_unit_id
ON weakness_items(learning_unit_id);

CREATE TABLE IF NOT EXISTS review_tasks (
  id TEXT PRIMARY KEY,
  weakness_item_id TEXT UNIQUE,
  document_id TEXT NOT NULL,
  learning_unit_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  source_attempt_id TEXT NOT NULL,
  action_type TEXT NOT NULL CHECK(action_type = 'review_learning_unit'),
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending', 'in_progress', 'awaiting_validation', 'validated')),
  created_at TEXT NOT NULL,
  started_at TEXT,
  action_completed_at TEXT,
  validation_attempt_id TEXT,
  validation_count INTEGER NOT NULL DEFAULT 0 CHECK(validation_count >= 0),
  validation_result TEXT
    CHECK(validation_result IS NULL OR validation_result IN ('correct', 'partial', 'wrong', 'unknown')),
  validated_at TEXT,
  FOREIGN KEY(weakness_item_id) REFERENCES weakness_items(id),
  FOREIGN KEY(document_id) REFERENCES documents(id),
  FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id),
  FOREIGN KEY(question_id) REFERENCES questions(id),
  FOREIGN KEY(source_attempt_id) REFERENCES answer_attempts(id),
  FOREIGN KEY(validation_attempt_id) REFERENCES answer_attempts(id)
);

CREATE INDEX IF NOT EXISTS idx_review_tasks_document_id
ON review_tasks(document_id);

CREATE INDEX IF NOT EXISTS idx_review_tasks_status
ON review_tasks(status);

CREATE TABLE IF NOT EXISTS review_validation_attempts (
  answer_attempt_id TEXT PRIMARY KEY,
  review_task_id TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_fingerprint TEXT NOT NULL,
  result TEXT NOT NULL CHECK(result IN ('correct', 'partial', 'wrong', 'unknown')),
  created_at TEXT NOT NULL,
  FOREIGN KEY(answer_attempt_id) REFERENCES answer_attempts(id),
  FOREIGN KEY(review_task_id) REFERENCES review_tasks(id),
  UNIQUE(review_task_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_review_validation_attempts_task_id
ON review_validation_attempts(review_task_id);

-- Slice 1A: stable identities and sealed definition sets; no learner state.
CREATE TABLE IF NOT EXISTS goals (
  id TEXT PRIMARY KEY NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS goal_versions (
  id TEXT PRIMARY KEY NOT NULL,
  goal_id TEXT NOT NULL,
  version_no INTEGER NOT NULL CHECK(typeof(version_no) = 'integer' AND version_no > 0),
  outcome_text TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('exam', 'mastery')),
  deadline TEXT,
  scope_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  sealed_at TEXT CHECK(sealed_at IS NULL OR length(trim(sealed_at)) > 0),
  UNIQUE(goal_id, version_no),
  FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE RESTRICT ON UPDATE RESTRICT
);

CREATE TABLE IF NOT EXISTS objectives (
  id TEXT PRIMARY KEY NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS objective_versions (
  id TEXT PRIMARY KEY NOT NULL,
  objective_id TEXT NOT NULL,
  version_no INTEGER NOT NULL CHECK(typeof(version_no) = 'integer' AND version_no > 0),
  action_text TEXT NOT NULL,
  content_text TEXT NOT NULL,
  condition_json TEXT NOT NULL,
  criterion_json TEXT NOT NULL,
  construct_family TEXT NOT NULL,
  grounding_snapshot_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  sealed_at TEXT CHECK(sealed_at IS NULL OR length(trim(sealed_at)) > 0),
  UNIQUE(objective_id, version_no),
  UNIQUE(objective_id, id),
  FOREIGN KEY(objective_id) REFERENCES objectives(id) ON DELETE RESTRICT ON UPDATE RESTRICT
);

CREATE TABLE IF NOT EXISTS goal_objective_bindings (
  goal_version_id TEXT NOT NULL,
  objective_id TEXT NOT NULL,
  objective_version_id TEXT NOT NULL,
  PRIMARY KEY(goal_version_id, objective_id),
  FOREIGN KEY(goal_version_id) REFERENCES goal_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(objective_id, objective_version_id) REFERENCES objective_versions(objective_id, id)
    ON DELETE RESTRICT ON UPDATE RESTRICT
);

CREATE TABLE IF NOT EXISTS objective_learning_unit_bindings (
  objective_version_id TEXT NOT NULL,
  learning_unit_id TEXT NOT NULL,
  document_id TEXT NOT NULL,
  content_revision_id TEXT NOT NULL,
  PRIMARY KEY(objective_version_id, learning_unit_id),
  FOREIGN KEY(objective_version_id) REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(learning_unit_id, document_id, content_revision_id)
    REFERENCES learning_units(id, document_id, content_revision_id) ON DELETE RESTRICT ON UPDATE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_goal_bindings_objective_version
  ON goal_objective_bindings(objective_version_id);
CREATE INDEX IF NOT EXISTS idx_objective_bindings_learning_unit
  ON objective_learning_unit_bindings(learning_unit_id, document_id, content_revision_id);

-- Reject REPLACE collisions too: SQLite may omit DELETE triggers for REPLACE.
CREATE TRIGGER IF NOT EXISTS goal_versions_insert_unsealed
BEFORE INSERT ON goal_versions
WHEN NEW.sealed_at IS NOT NULL OR EXISTS (
  SELECT 1 FROM goal_versions
  WHERE sealed_at IS NOT NULL
    AND (id = NEW.id OR (goal_id = NEW.goal_id AND version_no = NEW.version_no))
)
BEGIN SELECT RAISE(ABORT, 'version must be assembled unsealed; sealed version is immutable'); END;

CREATE TRIGGER IF NOT EXISTS goal_versions_immutable_update
BEFORE UPDATE ON goal_versions
WHEN OLD.sealed_at IS NOT NULL OR EXISTS (
  SELECT 1 FROM goal_versions
  WHERE sealed_at IS NOT NULL
    AND (id = NEW.id OR (goal_id = NEW.goal_id AND version_no = NEW.version_no))
)
BEGIN SELECT RAISE(ABORT, 'sealed version is immutable'); END;

CREATE TRIGGER IF NOT EXISTS goal_versions_immutable_delete
BEFORE DELETE ON goal_versions
WHEN OLD.sealed_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'sealed version is immutable'); END;

-- Reject REPLACE collisions too: SQLite may omit DELETE triggers for REPLACE.
CREATE TRIGGER IF NOT EXISTS objective_versions_insert_unsealed
BEFORE INSERT ON objective_versions
WHEN NEW.sealed_at IS NOT NULL OR EXISTS (
  SELECT 1 FROM objective_versions
  WHERE sealed_at IS NOT NULL
    AND (id = NEW.id OR (objective_id = NEW.objective_id AND version_no = NEW.version_no))
)
BEGIN SELECT RAISE(ABORT, 'version must be assembled unsealed; sealed version is immutable'); END;

CREATE TRIGGER IF NOT EXISTS objective_versions_immutable_update
BEFORE UPDATE ON objective_versions
WHEN OLD.sealed_at IS NOT NULL OR EXISTS (
  SELECT 1 FROM objective_versions
  WHERE sealed_at IS NOT NULL
    AND (id = NEW.id OR (objective_id = NEW.objective_id AND version_no = NEW.version_no))
)
BEGIN SELECT RAISE(ABORT, 'sealed version is immutable'); END;

CREATE TRIGGER IF NOT EXISTS objective_versions_immutable_delete
BEFORE DELETE ON objective_versions
WHEN OLD.sealed_at IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'sealed version is immutable'); END;

CREATE TRIGGER IF NOT EXISTS goal_objective_bindings_sealed_insert
BEFORE INSERT ON goal_objective_bindings
WHEN EXISTS (SELECT 1 FROM goal_versions WHERE id = NEW.goal_version_id AND sealed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sealed binding set is immutable'); END;

CREATE TRIGGER IF NOT EXISTS goal_objective_bindings_sealed_update
BEFORE UPDATE ON goal_objective_bindings
WHEN EXISTS (SELECT 1 FROM goal_versions WHERE id = OLD.goal_version_id AND sealed_at IS NOT NULL) OR EXISTS (SELECT 1 FROM goal_versions WHERE id = NEW.goal_version_id AND sealed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sealed binding set is immutable'); END;

CREATE TRIGGER IF NOT EXISTS goal_objective_bindings_sealed_delete
BEFORE DELETE ON goal_objective_bindings
WHEN EXISTS (SELECT 1 FROM goal_versions WHERE id = OLD.goal_version_id AND sealed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sealed binding set is immutable'); END;

CREATE TRIGGER IF NOT EXISTS objective_learning_unit_bindings_sealed_insert
BEFORE INSERT ON objective_learning_unit_bindings
WHEN EXISTS (SELECT 1 FROM objective_versions WHERE id = NEW.objective_version_id AND sealed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sealed binding set is immutable'); END;

CREATE TRIGGER IF NOT EXISTS objective_learning_unit_bindings_sealed_update
BEFORE UPDATE ON objective_learning_unit_bindings
WHEN EXISTS (SELECT 1 FROM objective_versions WHERE id = OLD.objective_version_id AND sealed_at IS NOT NULL) OR EXISTS (SELECT 1 FROM objective_versions WHERE id = NEW.objective_version_id AND sealed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sealed binding set is immutable'); END;

CREATE TRIGGER IF NOT EXISTS objective_learning_unit_bindings_sealed_delete
BEFORE DELETE ON objective_learning_unit_bindings
WHEN EXISTS (SELECT 1 FROM objective_versions WHERE id = OLD.objective_version_id AND sealed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'sealed binding set is immutable'); END;

-- Slice 3A: immutable decision facts and append-only activity. No persisted Claim.
CREATE UNIQUE INDEX IF NOT EXISTS uq_goal_exact_objective_version
  ON goal_objective_bindings(goal_version_id, objective_version_id);

CREATE TABLE IF NOT EXISTS decision_traces (
  id TEXT PRIMARY KEY NOT NULL,
  trace_version TEXT NOT NULL CHECK(trace_version = 'zhifan_decision_trace_v1'),
  goal_version_id TEXT NOT NULL,
  basis_json TEXT NOT NULL CHECK(json_valid(basis_json) AND json_type(basis_json) = 'object'),
  basis_fingerprint TEXT NOT NULL CHECK(length(basis_fingerprint) = 64
    AND basis_fingerprint NOT GLOB '*[^0-9a-f]*'),
  candidates_json TEXT NOT NULL CHECK(json_valid(candidates_json)
    AND json_type(candidates_json) = 'array' AND json_array_length(candidates_json) > 0),
  selected_candidate_id TEXT NOT NULL CHECK(length(trim(selected_candidate_id)) > 0),
  allocation TEXT NOT NULL CHECK(allocation IN ('SELECT', 'SWITCH', 'DEFER', 'STOP')),
  target_objective_version_id TEXT,
  from_objective_version_id TEXT,
  intervention TEXT CHECK(intervention IN ('BUILD', 'DIAGNOSE', 'VERIFY', 'MAINTAIN')),
  action_spec_json TEXT CHECK(action_spec_json IS NULL OR
    (json_valid(action_spec_json) AND json_type(action_spec_json) = 'object')),
  reason_codes_json TEXT NOT NULL CHECK(json_valid(reason_codes_json) AND json_type(reason_codes_json) = 'array'),
  provenance_json TEXT NOT NULL CHECK(json_valid(provenance_json) AND json_type(provenance_json) = 'object'),
  created_at TEXT NOT NULL,
  FOREIGN KEY(goal_version_id) REFERENCES goal_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(goal_version_id, target_objective_version_id)
    REFERENCES goal_objective_bindings(goal_version_id, objective_version_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(goal_version_id, from_objective_version_id)
    REFERENCES goal_objective_bindings(goal_version_id, objective_version_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CHECK(
    (allocation = 'SELECT' AND target_objective_version_id IS NOT NULL
      AND from_objective_version_id IS NULL AND intervention IS NOT NULL AND action_spec_json IS NOT NULL)
    OR (allocation = 'SWITCH' AND target_objective_version_id IS NOT NULL
      AND from_objective_version_id IS NOT NULL AND from_objective_version_id <> target_objective_version_id
      AND intervention IS NOT NULL AND action_spec_json IS NOT NULL)
    OR (allocation = 'DEFER' AND target_objective_version_id IS NOT NULL
      AND from_objective_version_id IS NULL AND intervention IS NULL AND action_spec_json IS NULL)
    OR (allocation = 'STOP' AND target_objective_version_id IS NULL
      AND from_objective_version_id IS NULL AND intervention IS NULL AND action_spec_json IS NULL)
  )
);
CREATE INDEX IF NOT EXISTS idx_decision_traces_goal ON decision_traces(goal_version_id);

CREATE TRIGGER IF NOT EXISTS decision_traces_insert_guard
BEFORE INSERT ON decision_traces
BEGIN
  SELECT RAISE(ABORT, 'decision id already exists')
    WHERE EXISTS (SELECT 1 FROM decision_traces WHERE id = NEW.id);
  SELECT RAISE(ABORT, 'decision requires exact sealed goal and full basis') WHERE
    NOT EXISTS (SELECT 1 FROM goal_versions WHERE id = NEW.goal_version_id AND sealed_at IS NOT NULL)
    OR json_extract(NEW.basis_json, '$.basisVersion') IS NOT 'zhifan_decision_basis_v1'
    OR json_extract(NEW.basis_json, '$.goalVersion.id') IS NOT NEW.goal_version_id
    OR json_extract(NEW.basis_json, '$.runtimeContext.formatVersion') IS NOT 1
    OR json_type(NEW.basis_json, '$.runtimeContext.constraints') IS NOT 'object'
    OR json_type(NEW.basis_json, '$.runtimeContext.currentObjectiveVersionId') NOT IN ('null', 'text')
    OR json_type(NEW.basis_json, '$.runtimeContext.currentObjectiveVersionId') IS NULL
    OR (json_extract(NEW.basis_json, '$.runtimeContext.currentObjectiveVersionId') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM goal_objective_bindings b WHERE b.goal_version_id = NEW.goal_version_id
        AND b.objective_version_id = json_extract(NEW.basis_json, '$.runtimeContext.currentObjectiveVersionId')))
    OR json_type(NEW.basis_json, '$.objectives') IS NOT 'array'
    OR json_array_length(NEW.basis_json, '$.objectives') IS NOT (
      SELECT COUNT(*) FROM goal_objective_bindings WHERE goal_version_id = NEW.goal_version_id)
    OR (SELECT COUNT(DISTINCT json_extract(value, '$.objectiveVersionId'))
        FROM json_each(NEW.basis_json, '$.objectives')) IS NOT json_array_length(NEW.basis_json, '$.objectives')
    OR EXISTS (SELECT 1 FROM json_each(NEW.basis_json, '$.objectives') p WHERE
      NOT EXISTS (SELECT 1 FROM goal_objective_bindings b WHERE b.goal_version_id = NEW.goal_version_id
        AND b.objective_version_id = json_extract(p.value, '$.objectiveVersionId')
        AND b.objective_id = json_extract(p.value, '$.objectiveId'))
      OR json_extract(p.value, '$.claimProfile.objectiveVersionId') IS NOT json_extract(p.value, '$.objectiveVersionId'));
  SELECT RAISE(ABORT, 'candidate IDs must be distinct nonempty text') WHERE
    (SELECT COUNT(DISTINCT json_extract(value, '$.id')) FROM json_each(NEW.candidates_json))
      <> json_array_length(NEW.candidates_json)
    OR EXISTS (SELECT 1 FROM json_each(NEW.candidates_json) WHERE json_type(value, '$.id') IS NOT 'text'
      OR length(trim(json_extract(value, '$.id'))) = 0);
  SELECT RAISE(ABORT, 'candidate outside exact goal or invalid allocation') WHERE EXISTS (
    SELECT 1 FROM json_each(NEW.candidates_json) c WHERE
      (json_extract(c.value, '$.targetObjectiveVersionId') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM goal_objective_bindings b WHERE b.goal_version_id = NEW.goal_version_id
          AND b.objective_version_id = json_extract(c.value, '$.targetObjectiveVersionId')))
      OR (json_extract(c.value, '$.fromObjectiveVersionId') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM goal_objective_bindings b WHERE b.goal_version_id = NEW.goal_version_id
          AND b.objective_version_id = json_extract(c.value, '$.fromObjectiveVersionId')))
      OR NOT COALESCE(
        (json_extract(c.value, '$.allocation') IN ('SELECT', 'SWITCH')
          AND json_type(c.value, '$.targetObjectiveVersionId') = 'text'
          AND json_extract(c.value, '$.intervention') IN ('BUILD', 'DIAGNOSE', 'VERIFY', 'MAINTAIN')
          AND json_type(c.value, '$.actionSpec') = 'object'
          AND json_extract(c.value, '$.actionSpec.formatVersion') = 1
          AND json_type(c.value, '$.actionSpec.kind') = 'text'
          AND length(trim(json_extract(c.value, '$.actionSpec.kind'))) > 0
          AND json_type(c.value, '$.actionSpec.payload') = 'object'
          AND ((json_extract(c.value, '$.allocation') = 'SELECT' AND json_type(c.value, '$.fromObjectiveVersionId') = 'null')
            OR (json_extract(c.value, '$.allocation') = 'SWITCH'
              AND json_type(c.value, '$.fromObjectiveVersionId') = 'text'
              AND json_extract(c.value, '$.fromObjectiveVersionId') = json_extract(NEW.basis_json, '$.runtimeContext.currentObjectiveVersionId')
              AND json_extract(c.value, '$.fromObjectiveVersionId') <> json_extract(c.value, '$.targetObjectiveVersionId'))))
        OR (json_extract(c.value, '$.allocation') IN ('DEFER', 'STOP')
          AND json_type(c.value, '$.fromObjectiveVersionId') = 'null'
          AND json_type(c.value, '$.intervention') = 'null' AND json_type(c.value, '$.actionSpec') = 'null'
          AND ((json_extract(c.value, '$.allocation') = 'DEFER' AND json_type(c.value, '$.targetObjectiveVersionId') = 'text')
            OR (json_extract(c.value, '$.allocation') = 'STOP' AND json_type(c.value, '$.targetObjectiveVersionId') = 'null'))), 0)
  );
  SELECT RAISE(ABORT, 'selected candidate projection mismatch') WHERE NOT EXISTS (
    SELECT 1 FROM json_each(NEW.candidates_json) c WHERE
      json_extract(c.value, '$.id') = NEW.selected_candidate_id
      AND json_extract(c.value, '$.allocation') IS NEW.allocation
      AND json_extract(c.value, '$.targetObjectiveVersionId') IS NEW.target_objective_version_id
      AND json_extract(c.value, '$.fromObjectiveVersionId') IS NEW.from_objective_version_id
      AND json_extract(c.value, '$.intervention') IS NEW.intervention
      AND json_extract(c.value, '$.actionSpec') IS json(NEW.action_spec_json)
  );
END;
CREATE TRIGGER IF NOT EXISTS decision_traces_immutable_update BEFORE UPDATE ON decision_traces
BEGIN SELECT RAISE(ABORT, 'decision trace is immutable'); END;
CREATE TRIGGER IF NOT EXISTS decision_traces_immutable_delete BEFORE DELETE ON decision_traces
BEGIN SELECT RAISE(ABORT, 'decision trace is immutable'); END;

CREATE TABLE IF NOT EXISTS action_events (
  id TEXT PRIMARY KEY NOT NULL,
  event_version TEXT NOT NULL CHECK(event_version = 'zhifan_action_event_v1'),
  decision_trace_id TEXT NOT NULL,
  event_type TEXT NOT NULL CHECK(event_type IN ('started', 'completed', 'abandoned')),
  attempt_ids_json TEXT NOT NULL CHECK(json_valid(attempt_ids_json) AND json_type(attempt_ids_json) = 'array'),
  reason_codes_json TEXT NOT NULL CHECK(json_valid(reason_codes_json) AND json_type(reason_codes_json) = 'array'),
  provenance_json TEXT NOT NULL CHECK(json_valid(provenance_json) AND json_type(provenance_json) = 'object'),
  created_at TEXT NOT NULL,
  FOREIGN KEY(decision_trace_id) REFERENCES decision_traces(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  UNIQUE(decision_trace_id, event_type),
  CHECK(event_type <> 'started' OR json_array_length(attempt_ids_json) = 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_action_events_terminal ON action_events(decision_trace_id)
  WHERE event_type IN ('completed', 'abandoned');
CREATE TRIGGER IF NOT EXISTS action_events_insert_guard BEFORE INSERT ON action_events
BEGIN
  SELECT RAISE(ABORT, 'action event id already exists') WHERE EXISTS (SELECT 1 FROM action_events WHERE id = NEW.id);
  SELECT RAISE(ABORT, 'decision has no executable action') WHERE NOT EXISTS (
    SELECT 1 FROM decision_traces WHERE id = NEW.decision_trace_id AND allocation IN ('SELECT', 'SWITCH'));
  SELECT RAISE(ABORT, 'terminal event requires prior start') WHERE NEW.event_type IN ('completed', 'abandoned')
    AND NOT EXISTS (SELECT 1 FROM action_events WHERE decision_trace_id = NEW.decision_trace_id AND event_type = 'started');
  -- Guard uniqueness explicitly too: OR REPLACE must never discard an event.
  SELECT RAISE(ABORT, 'action lifecycle conflict') WHERE EXISTS (
    SELECT 1 FROM action_events WHERE decision_trace_id = NEW.decision_trace_id
      AND (event_type = NEW.event_type OR (event_type IN ('completed', 'abandoned') AND NEW.event_type IN ('completed', 'abandoned'))));
  SELECT RAISE(ABORT, 'produced Attempts must exist and be distinct') WHERE
    (SELECT COUNT(DISTINCT value) FROM json_each(NEW.attempt_ids_json)) <> json_array_length(NEW.attempt_ids_json)
    OR EXISTS (SELECT 1 FROM json_each(NEW.attempt_ids_json) a WHERE a.type <> 'text'
      OR NOT EXISTS (SELECT 1 FROM answer_attempts WHERE id = a.value));
END;
CREATE TRIGGER IF NOT EXISTS action_events_immutable_update BEFORE UPDATE ON action_events
BEGIN SELECT RAISE(ABORT, 'action event is immutable'); END;
CREATE TRIGGER IF NOT EXISTS action_events_immutable_delete BEFORE DELETE ON action_events
BEGIN SELECT RAISE(ABORT, 'action event is immutable'); END;

-- JSON references avoid a third business table but retain RESTRICT semantics.
CREATE TRIGGER IF NOT EXISTS action_attempt_reference_delete BEFORE DELETE ON answer_attempts
WHEN EXISTS (SELECT 1 FROM action_events e, json_each(e.attempt_ids_json) a WHERE a.value = OLD.id)
BEGIN SELECT RAISE(ABORT, 'Attempt referenced by action history'); END;
CREATE TRIGGER IF NOT EXISTS action_attempt_reference_id_update BEFORE UPDATE OF id ON answer_attempts
WHEN NEW.id IS NOT OLD.id AND EXISTS (
  SELECT 1 FROM action_events e, json_each(e.attempt_ids_json) a WHERE a.value IN (OLD.id, NEW.id))
BEGIN SELECT RAISE(ABORT, 'Attempt referenced by action history'); END;
CREATE TRIGGER IF NOT EXISTS action_attempt_reference_replace BEFORE INSERT ON answer_attempts
WHEN EXISTS (SELECT 1 FROM answer_attempts WHERE id = NEW.id) AND EXISTS (
  SELECT 1 FROM action_events e, json_each(e.attempt_ids_json) a WHERE a.value = NEW.id)
BEGIN SELECT RAISE(ABORT, 'Attempt referenced by action history'); END;

-- Migration ledger (infrastructure, not domain data): app/storage/database.py
-- stamps the baseline once and records every applied step from
-- app/storage/migrations/. Steps are the only place new DDL may live.
--
-- checksum is the sha256 of the source that defines the row: the step's module
-- file, or this file for 0001_baseline. It is written once and verified on every
-- start; a recorded step whose code changed since it was applied makes startup
-- refuse rather than silently run a database against different code. NULL means
-- "applied before checksums existed" and is backfilled exactly once. That makes
-- this file frozen after release too: new DDL belongs in a migration step, not
-- in a new statement appended here.
CREATE TABLE IF NOT EXISTS schema_migrations (
  version TEXT PRIMARY KEY NOT NULL,
  applied_at TEXT NOT NULL,
  checksum TEXT
);
