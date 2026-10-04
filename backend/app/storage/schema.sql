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
