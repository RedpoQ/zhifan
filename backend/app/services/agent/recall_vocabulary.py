"""The vocabulary of the long-term-memory recall projection.

Split out of ``recall_projection`` (G11 file-size budget) and kept dependency-free
on purpose: the selector, the readers and their tests all name the same four
keys, the same seven refusal rules and the same three states, and there must be
exactly one place where those strings are written.

See ``docs/architecture/LONGTERM_MEMORY_CONTRACT.md`` §4.3 (keys), §4.4 (refusal
rules) and §5.4 (states).
"""

from __future__ import annotations

#: Candidate kinds, in the order §4.5 ranks them.
KIND_PENDING_ACTION = "pending_action"
KIND_WEAKNESS_RECURRENCE = "weakness_recurrence"
KIND_SAME_MATERIAL_EVIDENCE = "same_material_evidence"

#: §4.5: an unfinished action outranks a teaching input, which outranks a fact
#: the user already knows. Missing the first loses work; the second changes this
#: run's teaching; the third only repeats what is known.
KIND_PRIORITY = {
    KIND_PENDING_ACTION: 0,
    KIND_WEAKNESS_RECURRENCE: 1,
    KIND_SAME_MATERIAL_EVIDENCE: 2,
}

STATE_RECALLED = "recalled"
STATE_NONE = "none"
STATE_UNAVAILABLE = "unavailable"

#: Authorization vocabulary shared with personalized facts (A14 §5.2/§5.3).
AUTHORIZED_BY_SCOPE = "scope"
AUTHORIZED_BY_EXPLICIT_GRANT = "explicit_grant"
AUTHORIZED_BY_UNKNOWN = "unknown"

#: The recall keys (§4.3). K2 is a within-unit fact (the same normalized concept
#: twice), so it annotates an already K1-matched row instead of matching alone.
KEY_SAME_UNIT = "K1"
KEY_SAME_WEAKNESS = "K2"
KEY_SAME_OBJECTIVE = "K3"
KEY_SAME_ACTION = "K4"

#: The refusal rules (§4.4). Values are the counted identities used in
#: ``RecallProjection.rejections``; every row that is read goes through exactly
#: one of them or is admitted.
RULE_SCOPE = "R1"
RULE_UNAUTHORIZED = "R2"
RULE_NO_REQUEST = "R3"
RULE_EXISTENCE = "R4"
RULE_STALE = "R5"
RULE_CROSS_SUBJECT = "R6"
RULE_NOT_A_SOURCE = "R7"

RECALL_RULES = (
    RULE_SCOPE,
    RULE_UNAUTHORIZED,
    RULE_NO_REQUEST,
    RULE_EXISTENCE,
    RULE_STALE,
    RULE_CROSS_SUBJECT,
    RULE_NOT_A_SOURCE,
)

#: §2.1, read as a closed whitelist: a candidate may name a row of these tables
#: and no other. "What the model said last time" is not on the list (R7), so a
#: summary can never become a recall source.
RECALL_SOURCE_DOMAINS = frozenset(
    {
        "answer_attempts",
        "attempt_self_assessments",
        "objective_versions",
        "review_tasks",
        "study_threads",
        "weakness_items",
    }
)

DOMAIN_WEAKNESS = "weakness_items"
DOMAIN_ATTEMPT = "answer_attempts"
DOMAIN_REVIEW_TASK = "review_tasks"
DOMAIN_THREAD = "study_threads"

SOURCE_STATE_READY = "ready"
SOURCE_STATE_SUPERSEDED = "superseded"
SOURCE_STATE_MISSING = "missing"

#: Owners as they are named to the reader, so provenance points at the table's
#: owner rather than at this selector.
OWNER_WEAKNESS = "storage.repositories.list_weakness_items"
OWNER_ATTEMPT = "storage.repositories.list_answer_attempts"
OWNER_REVIEW_TASK = "review_task_service.list_review_tasks_for_document"
OWNER_THREAD = "study_thread_repository.find_threads_for_unit/list_threads"


__all__ = [
    "AUTHORIZED_BY_EXPLICIT_GRANT",
    "AUTHORIZED_BY_SCOPE",
    "AUTHORIZED_BY_UNKNOWN",
    "DOMAIN_ATTEMPT",
    "DOMAIN_REVIEW_TASK",
    "DOMAIN_THREAD",
    "DOMAIN_WEAKNESS",
    "KEY_SAME_ACTION",
    "KEY_SAME_OBJECTIVE",
    "KEY_SAME_UNIT",
    "KEY_SAME_WEAKNESS",
    "KIND_PENDING_ACTION",
    "KIND_PRIORITY",
    "KIND_SAME_MATERIAL_EVIDENCE",
    "KIND_WEAKNESS_RECURRENCE",
    "OWNER_ATTEMPT",
    "OWNER_REVIEW_TASK",
    "OWNER_THREAD",
    "OWNER_WEAKNESS",
    "RECALL_RULES",
    "RECALL_SOURCE_DOMAINS",
    "RULE_CROSS_SUBJECT",
    "RULE_EXISTENCE",
    "RULE_NOT_A_SOURCE",
    "RULE_NO_REQUEST",
    "RULE_SCOPE",
    "RULE_STALE",
    "RULE_UNAUTHORIZED",
    "SOURCE_STATE_MISSING",
    "SOURCE_STATE_READY",
    "SOURCE_STATE_SUPERSEDED",
    "STATE_NONE",
    "STATE_RECALLED",
    "STATE_UNAVAILABLE",
]
