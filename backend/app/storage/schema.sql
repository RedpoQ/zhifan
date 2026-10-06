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
  weakness_item_id TEXT NOT NULL UNIQUE,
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
