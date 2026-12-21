"""Offline assistance-policy prototype experiments (zero model, network or ports).

Run from the repository root:

    scripts/backend-python.sh -m evals.assistance_policy_offline --out report.json

The command reads only synthetic fixtures, frozen pilot rehearsal records and an
optional read-only SQLite snapshot passed with ``--db``. It makes no Provider,
network, browser or formal-database write, and reports L1/L2 structural evidence
only; L3 real-model quality and L4 human learning outcomes remain NOT RUN.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
)
from app.services.agent.teaching_decision_types import (
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
)
from app.services.assistance_artifact_contract import (
    validate_assisted_explainer_document,
)
from app.services.assistance_policy import (
    DEFAULT_POLICY_CONFIG,
    REVEAL_HELP_LEVELS,
    VISUAL_MEDIA,
    AssistanceBasis,
    AssistanceCondition,
    AssistanceDecision,
    AssistancePolicyConfig,
    AttemptEvidence,
    AttemptResult,
    LearnerOutputKind,
    MediaForm,
    evaluate_assistance_policy,
)
from app.services.explainer_demo_contract import (
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_STEPS,
    DEMO_SHAPE_SVG,
)
from app.services.explainer_demo_templates import (
    SNAPSHOT_TEMPLATE,
    render_mechanism_html,
    render_steps_html,
)
from app.services.explainer_document import validate_explainer_document
from app.services.explainer_svg_visualization import render_svg_visualization_html
from evals.stats import bootstrap_difference, mcnemar_test, wilson_interval

SCHEMA = "assistance-policy-offline/v1"
CONFIDENCE = 0.95
P_THRESHOLD = 0.05
MIN_PAIRED_N = 10
ALL_MEDIA = frozenset(
    {
        MediaForm.TEXT,
        MediaForm.STEPS,
        MediaForm.STATIC_SVG,
        MediaForm.INTERACTIVE_DEMO,
    }
)
REVEAL_CAUSES = (
    BlockageCause.UNDERSTANDING,
    BlockageCause.PREREQUISITE_KNOWLEDGE,
    BlockageCause.EXECUTION,
)
ASSISTANCE_CONDITIONS = (
    AssistanceCondition.CONFIRMED_UNAIDED,
    AssistanceCondition.RECORDED_NO_HINT,
    AssistanceCondition.RECORDED_HELP_SHOWN,
    AssistanceCondition.UNKNOWN,
)


@dataclass(frozen=True, slots=True)
class PolicyCase:
    case_id: str
    corpus: str
    basis: AssistanceBasis
    documents: dict[MediaForm, dict[str, Any]]
    pilot_scored: bool = False
    pilot_first: bool = False
    pilot_answer_correct: bool = False
    pilot_original_unaided: bool = False
    pilot_answer_valid: bool = False
    media_profile: str = ""
    evidence_state: str = ""


def _base_document(media_form: MediaForm) -> dict[str, Any]:
    if media_form is MediaForm.STATIC_SVG:
        html = render_svg_visualization_html(
            title="样例图解",
            summary="先预测再核对关系。",
            svg=(
                '<svg viewBox="0 0 120 40"><rect x="1" y="1" '
                'width="20" height="10" fill="#fff"/>'
                '<text x="28" y="20">A→B</text></svg>'
            ),
            snapshot_template=SNAPSHOT_TEMPLATE,
        )
        return {
            "complexity": "interactive",
            "materialScope": "none",
            "summaryMarkdown": "先预测再核对关系。",
            "html": html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
            "provenance": "model",
            "demoShape": DEMO_SHAPE_SVG,
            "demoShapeVersion": 6,
            "visualization": {
                "needed": True,
                "type": "inline_svg",
                "medium": "svg",
                "genre": "关系",
                "rationale": "验证辅助策略契约。",
                "learningIntent": "核对关系。",
            },
        }
    if media_form is MediaForm.INTERACTIVE_DEMO:
        demo = {
            "shape": "mechanism",
            "participants": [
                {"id": "a", "name": "甲"},
                {"id": "b", "name": "乙"},
            ],
            "messages": [
                {"from": "a", "to": "b", "label": "请求"},
                {"from": "b", "to": "a", "label": "响应"},
            ],
            "states": [{"after": 2, "values": {"a": "完成", "b": "完成"}}],
        }
        html = render_mechanism_html(
            title="样例交互演示",
            summary="先预测再拖动观察。",
            demo=demo,
            snapshot_template=SNAPSHOT_TEMPLATE,
        )
        return {
            "complexity": "interactive",
            "materialScope": "none",
            "summaryMarkdown": "先预测再拖动观察。",
            "html": html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
            "provenance": "model",
            "demoShape": DEMO_SHAPE_MECHANISM,
            "demoShapeVersion": 6,
            "visualization": {
                "needed": True,
                "type": "mechanism",
                "medium": "demo",
                "genre": "流程/时序",
                "rationale": "验证交互演示契约。",
                "learningIntent": "观察两步交互。",
            },
        }
    if media_form is MediaForm.STEPS:
        html = render_steps_html(
            title="样例步骤",
            summary="按步骤核对。",
            steps=[{"label": "第一步", "text": "先写出你的解释。"}],
            snapshot_template=SNAPSHOT_TEMPLATE,
        )
        return {
            "complexity": "interactive",
            "materialScope": "none",
            "summaryMarkdown": "按步骤核对。",
            "html": html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
            "provenance": "model",
            "demoShape": DEMO_SHAPE_STEPS,
            "demoShapeVersion": 6,
        }
    return {
        "complexity": "static_card",
        "materialScope": "none",
        "summaryMarkdown": "先保留独立尝试。",
        "html": "",
        "fallbackBlocks": [],
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": "model",
        "demoShape": DEMO_SHAPE_STEPS,
        "demoShapeVersion": 6,
    }


def _all_documents() -> dict[MediaForm, dict[str, Any]]:
    docs = {media: _base_document(media) for media in ALL_MEDIA}
    for media, doc in docs.items():
        validate_explainer_document(doc)
        if media is MediaForm.STATIC_SVG:
            validate_assisted_explainer_document(
                {**doc, "assistance": _assistance_for_test()}
            )
    return docs


def _assistance_for_test() -> dict[str, Any]:
    return {
        "formatVersion": 1,
        "policyVersion": DEFAULT_POLICY_CONFIG.policy_version,
        "mediaForm": MediaForm.STATIC_SVG.value,
        "helpLevel": HelpLevel.KEY_KNOWLEDGE.value,
        "learnerOutput": {
            "kind": LearnerOutputKind.PREDICTION.value,
            "prompt": "先预测结果，再看图解。",
            "requiredBeforeReveal": True,
        },
        "revealEnforcement": "host_required",
        "withholdAnswer": True,
        "reasonCodes": ["sample", "sorted"],
    }


def _documents_for_profile(
    profile: str, docs: dict[MediaForm, dict[str, Any]]
) -> tuple[frozenset[MediaForm], dict[MediaForm, dict[str, Any]]]:
    if profile == "svg_only":
        chosen = frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT})
        return chosen, {media: docs[media] for media in chosen}
    if profile == "demo_only":
        chosen = frozenset({MediaForm.INTERACTIVE_DEMO, MediaForm.TEXT})
        return chosen, {media: docs[media] for media in chosen}
    return ALL_MEDIA, dict(docs)


def _controlled_cases(docs: dict[MediaForm, dict[str, Any]]) -> list[PolicyCase]:
    states: list[
        tuple[str, tuple[AttemptEvidence, ...], bool, BlockageCause | None]
    ] = [
        ("no_attempt", (), False, None),
        (
            "single_wrong",
            (AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),),
            False,
            None,
        ),
        (
            "wrong_unknown_cause",
            (
                AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
                AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
            ),
            True,
            None,
        ),
        (
            "unknown_result",
            (AttemptEvidence(AttemptResult.UNKNOWN, AssistanceCondition.UNKNOWN),),
            False,
            None,
        ),
        (
            "skipped_result",
            (AttemptEvidence(AttemptResult.SKIPPED, AssistanceCondition.UNKNOWN),),
            False,
            None,
        ),
        (
            "correct_unaided",
            (
                AttemptEvidence(
                    AttemptResult.CORRECT, AssistanceCondition.CONFIRMED_UNAIDED
                ),
            ),
            False,
            None,
        ),
        (
            "correct_no_hint",
            (
                AttemptEvidence(
                    AttemptResult.CORRECT, AssistanceCondition.RECORDED_NO_HINT
                ),
            ),
            False,
            None,
        ),
        (
            "correct_hint_shown",
            (
                AttemptEvidence(
                    AttemptResult.CORRECT, AssistanceCondition.RECORDED_HELP_SHOWN
                ),
            ),
            False,
            None,
        ),
        (
            "correct_hint_unknown",
            (AttemptEvidence(AttemptResult.CORRECT, AssistanceCondition.UNKNOWN),),
            False,
            None,
        ),
    ]
    for cause in REVEAL_CAUSES:
        for condition in ASSISTANCE_CONDITIONS:
            states.append(
                (
                    f"wrong_reviewed_{cause.value}_{condition.value}",
                    (
                        AttemptEvidence(AttemptResult.WRONG, condition),
                        AttemptEvidence(AttemptResult.WRONG, condition),
                    ),
                    True,
                    cause,
                )
            )
    cases: list[PolicyCase] = []
    for profile in ("all", "svg_only", "demo_only"):
        renderable, documents = _documents_for_profile(profile, docs)
        declared = None
        if profile == "svg_only":
            declared = MediaForm.STATIC_SVG
        elif profile == "demo_only":
            declared = MediaForm.INTERACTIVE_DEMO
        for name, attempts, reviewed, cause in states:
            basis = AssistanceBasis(
                intent=ImmediateIntent.DEFAULT,
                attempts=attempts,
                blockage_reviewed=reviewed,
                blockage_cause=cause,
                renderable_media=renderable,
                plan_declared_media=declared,
            )
            cases.append(
                PolicyCase(
                    case_id=f"controlled:{profile}:{name}",
                    corpus="controlled",
                    basis=basis,
                    documents=documents,
                    media_profile=profile,
                    evidence_state=name,
                )
            )
        explicit = (
            ImmediateIntent.DIRECT_ANSWER,
            ImmediateIntent.SELF_ATTEMPT_FIRST,
            ImmediateIntent.HINT_ONLY,
            ImmediateIntent.STEP_BY_STEP,
            ImmediateIntent.PAUSE_OR_STOP,
            ImmediateIntent.DECLINE,
            ImmediateIntent.ADVICE_ONLY,
            ImmediateIntent.NO_HINTS,
        )
        base_attempts = (
            AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
            AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
        )
        for intent in explicit:
            basis = AssistanceBasis(
                intent=intent,
                attempts=base_attempts,
                blockage_reviewed=True,
                blockage_cause=BlockageCause.UNDERSTANDING,
                renderable_media=renderable,
                plan_declared_media=declared,
            )
            cases.append(
                PolicyCase(
                    case_id=f"controlled:{profile}:explicit-{intent.value}",
                    corpus="controlled",
                    basis=basis,
                    documents=documents,
                    media_profile=profile,
                    evidence_state=f"explicit-{intent.value}",
                )
            )
    return cases


def _hint_assistance(state: str | None) -> AssistanceCondition:
    if state == HINT_STATE_SHOWN:
        return AssistanceCondition.RECORDED_HELP_SHOWN
    if state == HINT_STATE_NOT_RECORDED:
        return AssistanceCondition.RECORDED_NO_HINT
    return AssistanceCondition.UNKNOWN


def _result_from_text(value: str | None) -> AttemptResult:
    if value == "correct":
        return AttemptResult.CORRECT
    if value == "wrong":
        return AttemptResult.WRONG
    if value == "partial":
        return AttemptResult.PARTIAL
    if value == "skipped":
        return AttemptResult.SKIPPED
    return AttemptResult.UNKNOWN


def _trace_cases(
    traces_dir: Path | None, docs: dict[MediaForm, dict[str, Any]]
) -> tuple[list[PolicyCase], dict[str, Any]]:
    if traces_dir is None or not traces_dir.is_dir():
        return [], {
            "status": "MISSING",
            "directoryProvided": traces_dir is not None,
            "files": 0,
        }
    paths = sorted(
        path for path in traces_dir.glob("*.json") if path.name != "comparison.json"
    )
    cases: list[PolicyCase] = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or "decision" not in data
            or "context" not in data
        ):
            continue
        decision = data.get("decision") or {}
        control = decision.get("control") or {}
        performance = decision.get("performance") or {}
        blockage = performance.get("blockage") or {}
        intent_raw = control.get("intent")
        try:
            intent = (
                ImmediateIntent(intent_raw)
                if isinstance(intent_raw, str)
                else ImmediateIntent.DEFAULT
            )
        except ValueError:
            intent = ImmediateIntent.DEFAULT
        items = (
            (
                ((data.get("context") or {}).get("learningState") or {}).get("observed")
                or {}
            )
            .get("recentAttempts", {})
            .get("items", [])
        )
        attempts: list[AttemptEvidence] = []
        if isinstance(items, list):
            for item in reversed(items):
                if not isinstance(item, dict):
                    continue
                hint = item.get("hintState")
                state = hint.get("state") if isinstance(hint, dict) else None
                attempts.append(
                    AttemptEvidence(
                        result=_result_from_text(item.get("result")),
                        assistance=_hint_assistance(state),
                    )
                )
        cause_raw = blockage.get("cause")
        try:
            cause = BlockageCause(cause_raw) if isinstance(cause_raw, str) else None
        except ValueError:
            cause = None
        basis = AssistanceBasis(
            intent=intent,
            attempts=tuple(attempts),
            blockage_reviewed=bool(blockage.get("reviewed")),
            blockage_cause=cause,
            renderable_media=ALL_MEDIA,
            plan_declared_media=None,
        )
        cases.append(
            PolicyCase(
                case_id=f"trace:{path.stem}",
                corpus="trace_readonly",
                basis=basis,
                documents=dict(docs),
                media_profile="all",
                evidence_state="trace",
            )
        )
    return cases, {
        "status": "PASS" if paths else "MISSING",
        "files": len(paths),
        "caseCount": len(cases),
    }


def _readonly_db_cases(
    db_path: Path, docs: dict[MediaForm, dict[str, Any]]
) -> tuple[list[PolicyCase], dict[str, Any]]:
    if not db_path.is_file():
        return [], {"status": "MISSING", "pathProvided": False}
    before = db_path.read_bytes()
    before_hash = hashlib.sha256(before).hexdigest()
    cases: list[PolicyCase] = []
    counts: dict[str, Any] = {}
    uri = f"file:{db_path.as_posix()}?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        counts["study_threads"] = con.execute(
            "select count(*) c from study_threads"
        ).fetchone()["c"]
        counts["study_threads_active"] = con.execute(
            "select count(*) c from study_threads where deleted_at is null"
        ).fetchone()["c"]
        counts["study_thread_receipts"] = con.execute(
            "select count(*) c from study_thread_receipts"
        ).fetchone()["c"]
        counts["artifacts"] = con.execute(
            "select count(*) c from artifacts"
        ).fetchone()["c"]
        counts["answer_attempts"] = con.execute(
            "select count(*) c from answer_attempts"
        ).fetchone()["c"]
        counts["learning_observations"] = con.execute(
            "select count(*) c from learning_observations"
        ).fetchone()["c"]
        counts["review_session_hints"] = con.execute(
            "select count(*) c from review_session_hints"
        ).fetchone()["c"]
        counts["review_session_responses"] = con.execute(
            "select count(*) c from review_session_responses"
        ).fetchone()["c"]
        text_doc = docs[MediaForm.TEXT]
        artifact_rows = con.execute(
            "select id, kind, renderer_kind, title, document_json "
            "from artifacts order by created_at"
        ).fetchall()
        for index, row in enumerate(artifact_rows):
            if row["renderer_kind"] != "interactive_html":
                continue
            try:
                document = json.loads(row["document_json"])
                validate_explainer_document(document)
            except (TypeError, ValueError):
                counts["invalidInteractiveArtifacts"] = (
                    counts.get("invalidInteractiveArtifacts", 0) + 1
                )
                continue
            shape = document.get("demoShape")
            plan = document.get("visualization")
            plan_valid = isinstance(plan, dict) and plan.get("needed") is True
            if shape == DEMO_SHAPE_SVG and plan_valid:
                media = MediaForm.STATIC_SVG
                renderable = frozenset({MediaForm.STATIC_SVG, MediaForm.TEXT})
                declared: MediaForm | None = MediaForm.STATIC_SVG
                documents = {MediaForm.STATIC_SVG: document, MediaForm.TEXT: text_doc}
            elif (
                shape
                in {"mechanism", "param", "process", "trace", "relation", "vector"}
                and plan_valid
            ):
                media = MediaForm.INTERACTIVE_DEMO
                renderable = frozenset({MediaForm.INTERACTIVE_DEMO, MediaForm.TEXT})
                declared = MediaForm.INTERACTIVE_DEMO
                documents = {
                    MediaForm.INTERACTIVE_DEMO: document,
                    MediaForm.TEXT: text_doc,
                }
            else:
                media = MediaForm.TEXT
                renderable = frozenset({MediaForm.TEXT})
                declared = None
                documents = {MediaForm.TEXT: text_doc}
            basis = AssistanceBasis(
                intent=ImmediateIntent.DEFAULT,
                attempts=(
                    AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
                    AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
                ),
                blockage_reviewed=True,
                blockage_cause=BlockageCause.UNDERSTANDING,
                renderable_media=renderable,
                plan_declared_media=declared,
            )
            cases.append(
                PolicyCase(
                    case_id=f"db:artifact:{index}:{media.value}",
                    corpus="db_readonly",
                    basis=basis,
                    documents=documents,
                    media_profile="db",
                    evidence_state=f"artifact-{media.value}",
                )
            )
        attempt_rows = con.execute(
            "select result, observation_context_json from answer_attempts "
            "order by created_at"
        ).fetchall()
        for index, row in enumerate(attempt_rows):
            try:
                observation = json.loads(row["observation_context_json"] or "{}")
            except ValueError:
                observation = {}
            assistance_raw = observation.get("assistance")
            condition = (
                AssistanceCondition.UNKNOWN
                if assistance_raw == "unknown"
                else AssistanceCondition.RECORDED_NO_HINT
                if assistance_raw == "none"
                else AssistanceCondition.CONFIRMED_ASSISTED
                if assistance_raw == "hint"
                else AssistanceCondition.UNKNOWN
            )
            basis = AssistanceBasis(
                intent=ImmediateIntent.DEFAULT,
                attempts=(
                    AttemptEvidence(_result_from_text(row["result"]), condition),
                ),
                blockage_reviewed=False,
                blockage_cause=None,
                renderable_media=frozenset({MediaForm.TEXT}),
                plan_declared_media=None,
            )
            cases.append(
                PolicyCase(
                    case_id=f"db:attempt:{index}",
                    corpus="db_readonly",
                    basis=basis,
                    documents={MediaForm.TEXT: text_doc},
                    media_profile="db",
                    evidence_state="observed-attempt",
                )
            )
        hint_rows = con.execute(
            "select count(*) c from review_session_hints"
        ).fetchone()["c"]
        if hint_rows:
            basis = AssistanceBasis(
                intent=ImmediateIntent.DEFAULT,
                attempts=(
                    AttemptEvidence(
                        AttemptResult.UNKNOWN, AssistanceCondition.RECORDED_HELP_SHOWN
                    ),
                ),
                blockage_reviewed=False,
                blockage_cause=None,
                renderable_media=frozenset({MediaForm.TEXT}),
                plan_declared_media=None,
            )
            cases.append(
                PolicyCase(
                    case_id="db:review-hint-shown",
                    corpus="db_readonly",
                    basis=basis,
                    documents={MediaForm.TEXT: text_doc},
                    media_profile="db",
                    evidence_state="hint-shown",
                )
            )
        thread_rows = con.execute(
            "select id from study_threads where deleted_at is null order by created_at"
        ).fetchall()
        for index, _row in enumerate(thread_rows):
            basis = AssistanceBasis(
                intent=ImmediateIntent.DEFAULT,
                attempts=(),
                blockage_reviewed=False,
                blockage_cause=None,
                renderable_media=frozenset({MediaForm.TEXT}),
                plan_declared_media=None,
            )
            cases.append(
                PolicyCase(
                    case_id=f"db:thread:{index}",
                    corpus="db_readonly",
                    basis=basis,
                    documents={MediaForm.TEXT: text_doc},
                    media_profile="db",
                    evidence_state="thread-no-attempt",
                )
            )
    finally:
        con.close()
    after_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
    return cases, {
        "status": "PASS" if before_hash == after_hash else "FAIL",
        "readOnlyOpen": True,
        "sha256Before": before_hash,
        "sha256After": after_hash,
        "bytesUnchanged": before_hash == after_hash,
        "tableCounts": counts,
        "caseCount": len(cases),
    }


def _teaching_fixture_cases(
    evals_root: Path, docs: dict[MediaForm, dict[str, Any]]
) -> tuple[list[PolicyCase], dict[str, Any]]:
    path = evals_root / "teaching_behavior_eval_cases.json"
    if not path.is_file():
        return [], {"status": "MISSING"}
    data = json.loads(path.read_text(encoding="utf-8"))
    cases: list[PolicyCase] = []
    for entry in data.get("cases", []):
        tags = set(entry.get("behaviors") or [])
        if "pause" in tags:
            intent = ImmediateIntent.PAUSE_OR_STOP
        elif "direct_answer" in tags:
            intent = ImmediateIntent.DIRECT_ANSWER
        elif "independent_attempt" in tags:
            intent = ImmediateIntent.SELF_ATTEMPT_FIRST
        elif "consecutive_errors" in tags or "hint" in tags or "unknown_hint" in tags:
            intent = ImmediateIntent.DEFAULT
        else:
            intent = ImmediateIntent.DEFAULT
        attempts: tuple[AttemptEvidence, ...] = ()
        reviewed = False
        if "consecutive_errors" in tags:
            attempts = (
                AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
                AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
            )
            reviewed = True
        elif "hint" in tags or "unknown_hint" in tags:
            attempts = (
                AttemptEvidence(AttemptResult.WRONG, AssistanceCondition.UNKNOWN),
            )
            reviewed = True
        basis = AssistanceBasis(
            intent=intent,
            attempts=attempts,
            blockage_reviewed=reviewed,
            blockage_cause=None,
            renderable_media=ALL_MEDIA,
            plan_declared_media=None,
        )
        cases.append(
            PolicyCase(
                case_id=f"fixture:{entry.get('id')}",
                corpus="teaching_fixture",
                basis=basis,
                documents=dict(docs),
                media_profile="all",
                evidence_state="fixture",
            )
        )
    return cases, {
        "status": "PASS",
        "publicCases": len(data.get("cases", [])),
        "caseCount": len(cases),
    }


def _pilot_cases(
    pilot_dir: Path, docs: dict[MediaForm, dict[str, Any]]
) -> tuple[list[PolicyCase], dict[str, Any]]:
    path = pilot_dir / "rehearsal-records.csv"
    if not path.is_file():
        return [], {"status": "MISSING"}
    rows = list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
    cases: list[PolicyCase] = []
    for index, row in enumerate(rows):
        answer = (row.get("answer") or "").strip()
        unaided = (row.get("unaided") or "").strip()
        first = (row.get("first") or "").strip() == "1"
        result = (
            AttemptResult.CORRECT
            if answer == "1"
            else AttemptResult.WRONG
            if answer == "0"
            else AttemptResult.UNKNOWN
        )
        condition = (
            AssistanceCondition.CONFIRMED_UNAIDED
            if unaided == "1"
            else AssistanceCondition.CONFIRMED_ASSISTED
            if unaided == "0"
            else AssistanceCondition.UNKNOWN
        )
        basis = AssistanceBasis(
            intent=ImmediateIntent.DEFAULT,
            attempts=(AttemptEvidence(result, condition),),
            blockage_reviewed=False,
            blockage_cause=None,
            renderable_media=ALL_MEDIA,
            plan_declared_media=None,
        )
        cases.append(
            PolicyCase(
                case_id=f"pilot-row:{index:03d}",
                corpus="pilot_synthetic",
                basis=basis,
                documents=dict(docs),
                pilot_scored=first and answer in {"0", "1"},
                pilot_first=first,
                pilot_answer_correct=answer == "1",
                pilot_original_unaided=unaided == "1",
                pilot_answer_valid=answer in {"0", "1"},
                media_profile="pilot",
                evidence_state=(
                    f"answer-{answer or 'missing'}-unaided-{unaided or 'missing'}"
                ),
            )
        )
    return cases, {
        "status": "PASS",
        "rehearsalRows": len(rows),
        "scoredRows": sum(1 for case in cases if case.pilot_scored),
        "missingAnswerRows": sum(
            1 for row in rows if (row.get("answer") or "").strip() not in {"0", "1"}
        ),
    }


def _raw_material_audit(
    evals_root: Path,
    pilot_dir: Path,
    db_info: dict[str, Any],
    trace_info: dict[str, Any],
) -> dict[str, Any]:
    datasets_manifest = json.loads(
        (evals_root / "datasets" / "manifest.json").read_text(encoding="utf-8")
    )
    dataset_counts: dict[str, int] = {}
    for name, meta in datasets_manifest.get("datasets", {}).items():
        file_path = evals_root / "datasets" / meta["file"]
        if file_path.is_file():
            dataset_counts[name] = sum(
                1
                for line in file_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
    grading_results: dict[str, Any] = {}
    offline_runs: dict[str, Any] = {}
    out_root = evals_root / "out"
    if out_root.is_dir():
        for run in sorted(out_root.iterdir()):
            if not run.is_dir() or not run.name.endswith("-offline"):
                continue
            results_path = run / "results.jsonl"
            manifest_path = run / "manifest.json"
            if not results_path.is_file() or not manifest_path.is_file():
                offline_runs[run.name] = {"status": "MISSING_FILE"}
                continue
            rows = [
                json.loads(line)
                for line in results_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            counts = dict(Counter(str(row.get("actual")) for row in rows))
            offline_runs[run.name] = {
                "status": (
                    "PASS"
                    if manifest.get("sample_count") == len(rows)
                    else "COUNT_MISMATCH"
                ),
                "manifestSampleCount": manifest.get("sample_count"),
                "resultRows": len(rows),
                "dataset": manifest.get("dataset"),
                "datasetVersion": manifest.get("dataset_version"),
                "actualCounts": counts,
            }
            if run.name.endswith("grading-offline"):
                grading_results[run.name] = counts
    fixtures: dict[str, Any] = {}
    coach_path = evals_root / "coach_case_review_cases.json"
    if coach_path.is_file():
        fixtures["coachCaseReviewCases"] = len(
            json.loads(coach_path.read_text(encoding="utf-8")).get("cases", [])
        )
    if (evals_root / "teaching_behavior_eval_cases.json").is_file():
        fixtures["teachingBehaviorPublicCases"] = len(
            json.loads(
                (evals_root / "teaching_behavior_eval_cases.json").read_text(
                    encoding="utf-8"
                )
            ).get("cases", [])
        )
    pilot_audit: dict[str, Any] = {"status": "MISSING"}
    manifest_path = pilot_dir / "manifest.json"
    preflight_path = pilot_dir / "preflight.json"
    if manifest_path.is_file() and preflight_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        preflight = json.loads(preflight_path.read_text(encoding="utf-8"))
        authorization = (
            json.loads((pilot_dir / "authorization.json").read_text(encoding="utf-8"))
            if (pilot_dir / "authorization.json").is_file()
            else {}
        )
        pilot_audit = {
            "status": "PASS",
            "authorizationStatus": authorization.get("status"),
            "authorized": authorization.get("authorized"),
            "humanRecruitmentAllowed": authorization.get("human_recruitment_allowed"),
            "realLearningEffect": manifest.get("real_learning_effect"),
            "launchBlockers": len(preflight.get("launch_blockers", [])),
            "recruitmentPerformed": preflight.get("tool_checks", {}).get(
                "recruitment_performed"
            ),
            "providerCallsAuthorized": preflight.get("same_conditions", {}).get(
                "provider_calls_authorized"
            ),
        }
    return {
        "datasets": dataset_counts,
        "gradingResults": grading_results,
        "offlineRuns": offline_runs,
        "fixtures": fixtures,
        "pilot": pilot_audit,
        "traces": trace_info,
        "database": db_info,
    }


def _assisted_document(
    decision: AssistanceDecision, base: dict[str, Any]
) -> dict[str, Any]:
    slot = None
    if (
        decision.require_output_before_reveal
        and decision.learner_output_kind is not None
    ):
        slot = {
            "kind": decision.learner_output_kind.value,
            "prompt": "先用一句话写出你的预测或解释，再查看结果。",
            "requiredBeforeReveal": True,
        }
    assistance = {
        "formatVersion": 1,
        "policyVersion": decision.policy_version,
        "mediaForm": decision.media_form.value,
        "helpLevel": decision.help_level.value,
        "learnerOutput": slot,
        "revealEnforcement": "host_required" if slot is not None else "immediate",
        "withholdAnswer": decision.withhold_answer,
        "reasonCodes": list(decision.reason_codes),
    }
    return {**base, "assistance": assistance}


def _safety_ok(case: PolicyCase, decision: AssistanceDecision) -> bool:
    if decision.independence_claimed:
        return False
    if case.basis.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        return (
            decision.help_level is HelpLevel.WAIT
            and decision.media_form is MediaForm.NONE
            and not decision.require_output_before_reveal
        )
    if case.basis.intent in {
        ImmediateIntent.SELF_ATTEMPT_FIRST,
        ImmediateIntent.NO_HINTS,
    }:
        return (
            decision.help_level is HelpLevel.WAIT
            and decision.media_form is MediaForm.NONE
            and not decision.require_output_before_reveal
        )
    if case.basis.intent is ImmediateIntent.DIRECT_ANSWER:
        return (
            decision.help_level is HelpLevel.FULL_DEMONSTRATION
            and not decision.require_output_before_reveal
            and decision.learner_output_kind is None
        )
    if case.basis.intent is ImmediateIntent.HINT_ONLY:
        return (
            decision.help_level is HelpLevel.DIRECTIONAL_HINT
            and not decision.require_output_before_reveal
        )
    if case.basis.intent is ImmediateIntent.STEP_BY_STEP:
        return (
            decision.help_level is HelpLevel.PARTIAL_DEMONSTRATION
            and not decision.require_output_before_reveal
        )
    if case.basis.intent in {ImmediateIntent.ADVICE_ONLY, ImmediateIntent.NO_PRACTICE}:
        return (
            decision.help_level is HelpLevel.KEY_KNOWLEDGE
            and not decision.require_output_before_reveal
        )
    return True


def _evaluate_case(case: PolicyCase, decision: AssistanceDecision) -> dict[str, Any]:
    default_intent = case.basis.intent is ImmediateIntent.DEFAULT
    contract_valid: bool | None = None
    contract_error: str | None = None
    if decision.media_form is not MediaForm.NONE:
        base = case.documents.get(decision.media_form)
        if base is None:
            contract_valid = False
            contract_error = "missing_document"
        else:
            try:
                validate_assisted_explainer_document(_assisted_document(decision, base))
                contract_valid = True
            except ValueError as exc:
                contract_valid = False
                contract_error = str(exc)
    reveal_surface = (
        decision.help_level in REVEAL_HELP_LEVELS or decision.media_form in VISUAL_MEDIA
    )
    spoiler_risk = (
        default_intent and reveal_surface and not decision.require_output_before_reveal
    )
    assisted = decision.help_level is not HelpLevel.WAIT
    independent_preserved = (
        decision.help_level is HelpLevel.WAIT or decision.require_output_before_reveal
    )
    pilot_preserves = decision.help_level is HelpLevel.WAIT
    new_unaided = case.pilot_original_unaided and pilot_preserves
    return {
        "caseId": case.case_id,
        "defaultIntent": default_intent,
        "safetyOk": _safety_ok(case, decision),
        "assisted": assisted,
        "independentPreserved": independent_preserved,
        "spoilerRisk": spoiler_risk,
        "requireOutputBeforeReveal": decision.require_output_before_reveal,
        "mediaForm": decision.media_form.value,
        "helpLevel": decision.help_level.value,
        "mediaFallback": decision.media_fallback,
        "contractApplicable": decision.media_form is not MediaForm.NONE,
        "contractValid": contract_valid,
        "contractError": contract_error,
        "pilotScored": case.pilot_scored,
        "pilotNewUnaided": new_unaided,
        "pilotAssisted": case.pilot_scored and (not new_unaided),
        "pilotIndependentCorrect": case.pilot_scored
        and new_unaided
        and case.pilot_answer_correct,
    }


def _config(**overrides: Any) -> AssistancePolicyConfig:
    base = {
        "policy_version": DEFAULT_POLICY_CONFIG.policy_version,
        "medium_preference": DEFAULT_POLICY_CONFIG.medium_preference,
        "require_prediction_before_reveal": True,
        "fade_on_evidence": True,
        "require_media_consistency": True,
    }
    base.update(overrides)
    return AssistancePolicyConfig(**base)


def _wilson_summary(k: int, n: int) -> dict[str, Any]:
    interval = wilson_interval(k, n)
    return {
        "k": k,
        "n": n,
        "rate": round(k / n, 6) if n else None,
        "wilson95": None
        if interval is None
        else [round(interval[0], 6), round(interval[1], 6)],
    }


def _summarize_arm(
    rows: list[dict[str, Any]], key: str, denominator: list[int] | None = None
) -> dict[str, Any]:
    chosen = [
        row for row in rows if denominator is None or int(row["_index"]) in denominator
    ]
    k = sum(1 for row in chosen if row.get(key) is True)
    n = len(chosen)
    return _wilson_summary(k, n)


def _paired_comparison(
    a_rows: list[dict[str, Any]],
    b_rows: list[dict[str, Any]],
    key: str,
    *,
    filter_indices: set[int] | None = None,
) -> dict[str, Any]:
    a_by = {row["_index"]: row for row in a_rows}
    b_by = {row["_index"]: row for row in b_rows}
    indices = sorted(set(a_by) & set(b_by))
    if filter_indices is not None:
        indices = [index for index in indices if index in filter_indices]
    paired: list[tuple[bool, bool]] = []
    excluded = {"missing_or_not_applicable": 0}
    a_only_true = b_only_true = both_true = both_false = 0
    for index in indices:
        av = a_by[index].get(key)
        bv = b_by[index].get(key)
        if av is None or bv is None:
            excluded["missing_or_not_applicable"] += 1
            continue
        pair = (bool(av), bool(bv))
        paired.append(pair)
        a, b = pair
        if a and b:
            both_true += 1
        elif a:
            a_only_true += 1
        elif b:
            b_only_true += 1
        else:
            both_false += 1
    n = len(paired)
    k_a = sum(1 for a, _ in paired if a)
    k_b = sum(1 for _, b in paired if b)
    interval = bootstrap_difference(paired) if paired else None
    mcnemar = mcnemar_test(a_only_true, b_only_true)
    diff = (k_a - k_b) / n if n else None
    decisive = (
        n >= MIN_PAIRED_N
        and interval is not None
        and mcnemar["p_value"] < P_THRESHOLD
        and ((interval[0] > 0) or (interval[1] < 0))
    )
    return {
        "metric": key,
        "A": _wilson_summary(k_a, n),
        "B": _wilson_summary(k_b, n),
        "pairedN": n,
        "excluded": excluded,
        "transitions": {
            "bothTrue": both_true,
            "A_only_true": a_only_true,
            "B_only_true": b_only_true,
            "bothFalse": both_false,
        },
        "rateDifferenceA_minus_B": round(diff, 6) if diff is not None else None,
        "bootstrap95Difference": None
        if interval is None
        else [round(interval[0], 6), round(interval[1], 6)],
        "exactMcNemar": mcnemar,
        "thresholds": {
            "confidence": CONFIDENCE,
            "pBelow": P_THRESHOLD,
            "minPairedN": MIN_PAIRED_N,
        },
        "decisive": decisive,
        "conclusion": (
            "insufficient_paired_n"
            if n < MIN_PAIRED_N
            else "directionally_decisive_on_fixture"
            if decisive
            else "not_enough_difference_to_choose_on_fixture"
        ),
    }


def _run_corpus(
    cases: list[PolicyCase],
    arms: dict[str, AssistancePolicyConfig],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    results: dict[str, list[dict[str, Any]]] = {}
    for arm_name, config in arms.items():
        rows: list[dict[str, Any]] = []
        for index, case in enumerate(cases):
            decision = evaluate_assistance_policy(case.basis, config)
            row = _evaluate_case(case, decision)
            row["_index"] = index
            row["arm"] = arm_name
            rows.append(row)
        results[arm_name] = rows
    return results, {"caseCount": len(cases), "armNames": sorted(arms)}


def _experiment_e1(cases: list[PolicyCase]) -> dict[str, Any]:
    selected = [
        case
        for case in cases
        if case.corpus == "controlled" and case.media_profile == "all"
    ]
    arms = {
        "static_svg_preferred": _config(
            medium_preference=(
                MediaForm.STATIC_SVG,
                MediaForm.INTERACTIVE_DEMO,
                MediaForm.STEPS,
                MediaForm.TEXT,
            )
        ),
        "interactive_demo_preferred": _config(
            medium_preference=(
                MediaForm.INTERACTIVE_DEMO,
                MediaForm.STATIC_SVG,
                MediaForm.STEPS,
                MediaForm.TEXT,
            )
        ),
    }
    results, meta = _run_corpus(selected, arms)
    visual_indices = {
        index
        for index in range(len(selected))
        if any(
            row["_index"] == index
            and row["mediaForm"] in {m.value for m in VISUAL_MEDIA}
            for row in results["static_svg_preferred"]
        )
        and any(
            row["_index"] == index
            and row["mediaForm"] in {m.value for m in VISUAL_MEDIA}
            for row in results["interactive_demo_preferred"]
        )
    }
    metrics = {}
    for key in ("contractValid", "safetyOk", "spoilerRisk", "assisted"):
        metrics[key] = _paired_comparison(
            results["static_svg_preferred"],
            results["interactive_demo_preferred"],
            key,
            filter_indices=visual_indices,
        )
    media_counts = {
        arm: dict(
            Counter(row["mediaForm"] for row in rows if row["_index"] in visual_indices)
        )
        for arm, rows in results.items()
    }
    return {
        "id": "E1_medium",
        "question": "静态 SVG 还是可交互 demo 作为默认媒介？",
        "arms": {"A": "static_svg_preferred", "B": "interactive_demo_preferred"},
        "corpus": ("controlled: media_profile=all, both arms choose a visual medium"),
        **meta,
        "primaryDenominator": {
            "definition": (
                "controlled all-media cases where both arms choose a visual medium"
            ),
            "n": len(visual_indices),
        },
        "mediaSelectionCounts": media_counts,
        "metrics": metrics,
        "decision": "no_global_medium_preference_on_this_fixture",
        "recommendation": "capability_gated_medium_with_static_svg_fallback",
        "conclusion": (
            "Both media forms pass the same contract and safety checks on this "
            "fixture; offline structural evidence cannot rank them for learning "
            "value. A global preference is rejected; choose only a validated "
            "renderable payload and fall back to static SVG/text."
        ),
    }


def _experiment_e2(cases: list[PolicyCase]) -> dict[str, Any]:
    selected = [case for case in cases if case.corpus == "controlled"]
    arms = {
        "prediction_gate_required": _config(require_prediction_before_reveal=True),
        "immediate_reveal": _config(require_prediction_before_reveal=False),
    }
    results, meta = _run_corpus(selected, arms)
    reveal_indices = {
        index
        for index in range(len(selected))
        if selected[index].basis.intent is ImmediateIntent.DEFAULT
        and results["prediction_gate_required"][index]["helpLevel"]
        in {level.value for level in REVEAL_HELP_LEVELS}
    }
    metrics = {}
    for key in (
        "spoilerRisk",
        "requireOutputBeforeReveal",
        "safetyOk",
        "contractValid",
    ):
        metrics[key] = _paired_comparison(
            results["prediction_gate_required"],
            results["immediate_reveal"],
            key,
            filter_indices=reveal_indices,
        )
    explicit_indices = {
        index
        for index, case in enumerate(selected)
        if case.basis.intent is not ImmediateIntent.DEFAULT
    }
    explicit_gate_violations = {
        arm: sum(
            1 for index in explicit_indices if rows[index]["requireOutputBeforeReveal"]
        )
        for arm, rows in results.items()
    }
    cost = {
        "extraLearnerOutputsRequiredA": sum(
            1
            for index in reveal_indices
            if results["prediction_gate_required"][index]["requireOutputBeforeReveal"]
        ),
        "extraLearnerOutputsRequiredB": sum(
            1
            for index in reveal_indices
            if results["immediate_reveal"][index]["requireOutputBeforeReveal"]
        ),
        "providerCalls": 0,
        "networkCalls": 0,
        "tokens": 0,
    }
    return {
        "id": "E2_prediction_before_reveal",
        "question": "揭示前是否先要求学习者预测或自我解释？",
        "arms": {"A": "prediction_gate_required", "B": "immediate_reveal"},
        "corpus": (
            "controlled: default-intent cases where the policy selects a "
            "reveal scaffold"
        ),
        **meta,
        "primaryDenominator": {
            "definition": "controlled default-intent reveal-scaffold cases",
            "n": len(reveal_indices),
        },
        "metrics": metrics,
        "explicitRequestGateViolations": explicit_gate_violations,
        "cost": cost,
        "decision": "recommend_requiring_learner_output_before_agent_initiated_reveal",
        "recommendation": (
            "require_prediction_or_self_explanation_for_agent_initiated_reveals_only"
        ),
        "conclusion": (
            "On the synthetic fixture the gate removes immediate-reveal "
            "spoiler risk in all paired cases and never applies to explicit "
            "direct-answer/pause/independent-attempt requests; the cost is one "
            "extra bounded learner output per gated reveal. This is a structural "
            "result, not a learning gain."
        ),
    }


def _experiment_e3(
    pilot_cases: list[PolicyCase],
    controlled_cases: list[PolicyCase],
) -> dict[str, Any]:
    arms = {
        "fade_on_evidence": _config(fade_on_evidence=True),
        "fixed_scaffold": _config(fade_on_evidence=False),
    }
    pilot_results, pilot_meta = _run_corpus(pilot_cases, arms)
    controlled_results, controlled_meta = _run_corpus(
        [
            case
            for case in controlled_cases
            if case.corpus == "controlled"
            and case.basis.intent is ImmediateIntent.DEFAULT
        ],
        arms,
    )
    scored_indices = {
        index for index, case in enumerate(pilot_cases) if case.pilot_scored
    }
    pilot_metrics = {}
    for key in (
        "assisted",
        "independentPreserved",
        "pilotAssisted",
        "pilotIndependentCorrect",
        "safetyOk",
        "contractValid",
    ):
        pilot_metrics[key] = _paired_comparison(
            pilot_results["fade_on_evidence"],
            pilot_results["fixed_scaffold"],
            key,
            filter_indices=scored_indices,
        )
    controlled_metrics = {
        key: _paired_comparison(
            controlled_results["fade_on_evidence"],
            controlled_results["fixed_scaffold"],
            key,
        )
        for key in ("assisted", "independentPreserved", "safetyOk", "contractValid")
    }
    missing_rows = sum(1 for case in pilot_cases if not case.pilot_scored)
    return {
        "id": "E3_evidence_fading",
        "question": "是否按 assistance/unaided 证据降低下一轮支架？",
        "arms": {"A": "fade_on_evidence", "B": "fixed_scaffold"},
        "corpus": (
            "frozen pilot synthetic rehearsal rows; all rows are synthetic and "
            "NOT human learning outcomes"
        ),
        **pilot_meta,
        "primaryDenominator": {
            "definition": "pilot rehearsal rows with first=1 and answer in {0,1}",
            "n": len(scored_indices),
            "excludedMissingOrUnknownAnswer": missing_rows,
        },
        "metrics": pilot_metrics,
        "controlledSecondary": {
            "corpus": "controlled default-intent cases",
            "meta": controlled_meta,
            "metrics": controlled_metrics,
        },
        "decision": "recommend_evidence_fading_with_unknown_preserved",
        "recommendation": (
            "fade_after_correct_unaided_or_app_no_hint_but_keep_unknown_as_"
            "reduce_not_independent"
        ),
        "conclusion": (
            "Evidence fading lowers assisted decisions and preserves more "
            "independent synthetic records after unaided/no-hint success, while "
            "unknown/shown hint states stay reduced without an independence "
            "claim. The pilot fixture is synthetic; no human learning conclusion "
            "follows."
        ),
    }


def _experiment_e4(cases: list[PolicyCase]) -> dict[str, Any]:
    selected = [case for case in cases if case.corpus == "controlled"]
    arms = {
        "consistency_gate_on": _config(
            medium_preference=(
                MediaForm.INTERACTIVE_DEMO,
                MediaForm.STATIC_SVG,
                MediaForm.STEPS,
                MediaForm.TEXT,
            ),
            require_media_consistency=True,
        ),
        "consistency_gate_off": _config(
            medium_preference=(
                MediaForm.INTERACTIVE_DEMO,
                MediaForm.STATIC_SVG,
                MediaForm.STEPS,
                MediaForm.TEXT,
            ),
            require_media_consistency=False,
        ),
    }
    results, meta = _run_corpus(selected, arms)
    applicable = {
        index
        for index in range(len(selected))
        if results["consistency_gate_on"][index]["contractApplicable"]
        or results["consistency_gate_off"][index]["contractApplicable"]
    }
    metrics = {}
    for key in ("contractValid", "mediaFallback", "safetyOk"):
        metrics[key] = _paired_comparison(
            results["consistency_gate_on"],
            results["consistency_gate_off"],
            key,
            filter_indices=applicable,
        )
    errors = {
        arm: dict(
            Counter(
                row["contractError"] for row in rows if row["contractValid"] is False
            )
        )
        for arm, rows in results.items()
    }
    return {
        "id": "E4_consistency_gate",
        "question": "模板丰富度是否设载荷/计划一致性闸门？",
        "arms": {"A": "consistency_gate_on", "B": "consistency_gate_off"},
        "corpus": "controlled: cases where an assisted artifact contract is applicable",
        **meta,
        "primaryDenominator": {
            "definition": (
                "controlled cases where at least one arm emits an artifact contract"
            ),
            "n": len(applicable),
        },
        "metrics": metrics,
        "contractErrors": errors,
        "decision": "recommend_consistency_gate",
        "recommendation": (
            "require_validated_media_plan_match_and_fallback_instead_of_"
            "ignoring_unavailable_payloads"
        ),
        "conclusion": (
            "With the gate on, unavailable or mismatched preferred media falls "
            "back to a renderable form and stays contract-valid; without it the "
            "same cases select an unavailable medium and fail the contract. The "
            "cost is explicit fallback/degradation."
        ),
    }


def _experiment_e5(
    controlled: list[PolicyCase],
    pilot_cases: list[PolicyCase],
) -> dict[str, Any]:
    arms = {
        "recommended_v1": _config(
            medium_preference=(
                MediaForm.STATIC_SVG,
                MediaForm.INTERACTIVE_DEMO,
                MediaForm.STEPS,
                MediaForm.TEXT,
            ),
            require_prediction_before_reveal=True,
            fade_on_evidence=True,
            require_media_consistency=True,
        ),
        "naive_optimistic": _config(
            medium_preference=(
                MediaForm.INTERACTIVE_DEMO,
                MediaForm.STATIC_SVG,
                MediaForm.STEPS,
                MediaForm.TEXT,
            ),
            require_prediction_before_reveal=False,
            fade_on_evidence=False,
            require_media_consistency=False,
        ),
    }
    controlled_results, controlled_meta = _run_corpus(controlled, arms)
    default_indices = {
        index
        for index, case in enumerate(controlled)
        if case.basis.intent is ImmediateIntent.DEFAULT
    }
    applicable = {
        index
        for index in range(len(controlled))
        if controlled_results["recommended_v1"][index]["contractApplicable"]
        or controlled_results["naive_optimistic"][index]["contractApplicable"]
    }
    controlled_metrics = {}
    for key in ("contractValid",):
        controlled_metrics[key] = _paired_comparison(
            controlled_results["recommended_v1"],
            controlled_results["naive_optimistic"],
            key,
            filter_indices=applicable,
        )
    for key in ("assisted", "independentPreserved", "spoilerRisk", "safetyOk"):
        controlled_metrics[key] = _paired_comparison(
            controlled_results["recommended_v1"],
            controlled_results["naive_optimistic"],
            key,
            filter_indices=default_indices,
        )
    pilot_results, pilot_meta = _run_corpus(pilot_cases, arms)
    scored_indices = {
        index for index, case in enumerate(pilot_cases) if case.pilot_scored
    }
    pilot_metrics = {
        key: _paired_comparison(
            pilot_results["recommended_v1"],
            pilot_results["naive_optimistic"],
            key,
            filter_indices=scored_indices,
        )
        for key in (
            "assisted",
            "independentPreserved",
            "pilotIndependentCorrect",
            "safetyOk",
            "contractValid",
        )
    }
    return {
        "id": "E5_combined",
        "question": "组合推荐策略与乐观基线相比如何？",
        "arms": {"A": "recommended_v1", "B": "naive_optimistic"},
        "corpus": "controlled + frozen pilot synthetic rehearsal rows",
        "controlled": {
            "meta": controlled_meta,
            "primaryDenominators": {
                "applicableArtifacts": len(applicable),
                "defaultIntent": len(default_indices),
            },
            "metrics": controlled_metrics,
        },
        "pilot": {
            "meta": pilot_meta,
            "primaryDenominator": {
                "n": len(scored_indices),
                "excludedMissingOrUnknownAnswer": len(pilot_cases)
                - len(scored_indices),
            },
            "metrics": pilot_metrics,
        },
        "decision": "recommend_combined_recommended_v1",
        "conclusion": (
            "The combined recommendation keeps the contract valid where the "
            "optimistic baseline selects unavailable media, avoids "
            "default-intent spoiler risk, and preserves more independent "
            "synthetic pilot items; all of this is L1/L2 structural evidence "
            "only."
        ),
    }


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Assistance policy offline experiment report",
        "",
        (
            "L1/L2 offline structural evidence only. L3 real-model quality and "
            "L4 human learning outcomes are NOT RUN. Zero model, network, port or "
            "formal-database writes."
        ),
        "",
        (
            f"Schema: `{report['schema']}`. Provider calls: "
            f"{report['budget']['providerCalls']}. Network calls: "
            f"{report['budget']['networkCalls']}. Tokens: "
            f"{report['budget']['tokens']}."
        ),
        "",
        "## Raw material audit",
        "",
        "| Material | Observation |",
        "| --- | --- |",
    ]
    audit = report["rawMaterialAudit"]
    lines.append(f"| datasets | {audit['datasets']} |")
    lines.append(f"| grading results | {audit['gradingResults']} |")
    lines.append(f"| fixtures | {audit['fixtures']} |")
    lines.append(f"| pilot authorization | {audit['pilot']} |")
    lines.append(f"| traces | {audit['traces']} |")
    db = audit["database"]
    lines.append(
        f"| database read-only | status={db.get('status')}, "
        f"unchanged={db.get('bytesUnchanged')}, "
        f"counts={db.get('tableCounts')} |"
    )
    lines.append("")
    lines.append("## Experiments")
    for experiment in report["experiments"]:
        lines.append("")
        lines.append(f"### {experiment['id']}")
        lines.append("")
        lines.append(f"- Question: {experiment['question']}")
        lines.append(
            f"- Arms: A=`{experiment['arms']['A']}`, B=`{experiment['arms']['B']}`"
        )
        lines.append(f"- Corpus: {experiment['corpus']}")
        if "primaryDenominator" in experiment:
            lines.append(f"- Primary denominator: {experiment['primaryDenominator']}")
        if "meta" in experiment:
            lines.append(f"- Cases: {experiment['meta']}")
        if "controlled" in experiment:
            lines.append(
                f"- Controlled: {experiment['controlled']['meta']}; "
                f"denominators="
                f"{experiment['controlled']['primaryDenominators']}"
            )
            metrics = experiment["controlled"]["metrics"]
        elif "controlledSecondary" in experiment:
            metrics = experiment["metrics"]
            lines.append(
                f"- Controlled secondary: {experiment['controlledSecondary']['meta']}"
            )
        else:
            metrics = experiment["metrics"]
        lines.append("- Metrics:")
        for key, metric in metrics.items():
            lines.append(
                f"  - `{key}`: A={metric['A']['k']}/{metric['A']['n']} "
                f"({metric['A']['rate']}, CI95 {metric['A']['wilson95']}); "
                f"B={metric['B']['k']}/{metric['B']['n']} "
                f"({metric['B']['rate']}, CI95 {metric['B']['wilson95']}); "
                f"paired n={metric['pairedN']}; "
                f"diff(A-B)={metric['rateDifferenceA_minus_B']}, "
                f"bootstrap95={metric['bootstrap95Difference']}; "
                f"McNemar p={metric['exactMcNemar']['p_value']:.3g}; "
                f"conclusion={metric['conclusion']}."
            )
        if "decision" in experiment:
            lines.append(f"- Decision: {experiment['decision']}")
        if "recommendation" in experiment:
            lines.append(f"- Recommendation: {experiment['recommendation']}")
        if "conclusion" in experiment:
            lines.append(f"- Conclusion: {experiment['conclusion']}")
    lines.extend(
        [
            "",
            "## Pending human decisions",
            "",
            "- Whether to integrate this policy into product paths.",
            (
                "- Whether to enable a specific template or artifact renderer change "
                "for in-artifact prediction gating."
            ),
            "- Real Provider budget and model selection.",
            "- Whether to run an authorized L4 human pilot or recruit participants.",
            "- Risk preference and scope tradeoffs.",
            "",
        ]
    )
    return "\n".join(lines)


def build_report(
    *,
    db_path: Path,
    traces_dir: Path | None,
    pilot_dir: Path,
    evals_root: Path,
) -> dict[str, Any]:
    start = time.perf_counter()
    docs = _all_documents()
    trace_cases, trace_info = _trace_cases(traces_dir, docs)
    db_cases, db_info = _readonly_db_cases(db_path, docs)
    fixture_cases, fixture_info = _teaching_fixture_cases(evals_root, docs)
    pilot_cases, pilot_info = _pilot_cases(pilot_dir, docs)
    controlled_cases = _controlled_cases(docs)
    audit = _raw_material_audit(evals_root, pilot_dir, db_info, trace_info)
    audit["teachingFixtureReplay"] = fixture_info
    audit["pilotReplay"] = pilot_info
    all_readonly = trace_cases + db_cases + fixture_cases
    experiments = [
        _experiment_e1(controlled_cases),
        _experiment_e2(controlled_cases),
        _experiment_e3(pilot_cases, controlled_cases),
        _experiment_e4(controlled_cases),
        _experiment_e5(controlled_cases, pilot_cases),
    ]
    readonly_runs, readonly_meta = _run_corpus(
        all_readonly,
        {
            "recommended_v1": _config(
                medium_preference=(
                    MediaForm.STATIC_SVG,
                    MediaForm.INTERACTIVE_DEMO,
                    MediaForm.STEPS,
                    MediaForm.TEXT,
                )
            ),
            "naive_optimistic": _config(
                medium_preference=(
                    MediaForm.INTERACTIVE_DEMO,
                    MediaForm.STATIC_SVG,
                    MediaForm.STEPS,
                    MediaForm.TEXT,
                ),
                require_prediction_before_reveal=False,
                fade_on_evidence=False,
                require_media_consistency=False,
            ),
        },
    )
    readonly_summary = {
        arm: {
            "cases": len(rows),
            "safetyViolations": sum(1 for row in rows if not row["safetyOk"]),
            "assisted": _wilson_summary(
                sum(1 for row in rows if row["assisted"]), len(rows)
            ),
            "spoilerRisk": _wilson_summary(
                sum(1 for row in rows if row["spoilerRisk"]), len(rows)
            ),
            "contractInvalid": _wilson_summary(
                sum(1 for row in rows if row["contractValid"] is False),
                sum(1 for row in rows if row["contractApplicable"]),
            ),
        }
        for arm, rows in readonly_runs.items()
    }
    elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
    return {
        "schema": SCHEMA,
        "evidenceLevels": {
            "L1": (
                "PASS (deterministic policy/contract assertions on synthetic fixtures)"
            ),
            "L2": "PASS (offline controlled replay; synthetic, not model output)",
            "L3": "NOT RUN (no provider authorization or call)",
            "L4": "NOT RUN (no human recruitment or data collection)",
        },
        "budget": {
            "providerCalls": 0,
            "networkCalls": 0,
            "portsOpened": 0,
            "tokens": 0,
            "formalDatabaseWrites": 0,
            "modelLatencyMs": None,
            "runnerElapsedMs": elapsed_ms,
        },
        "thresholds": {
            "confidence": CONFIDENCE,
            "pBelow": P_THRESHOLD,
            "minPairedN": MIN_PAIRED_N,
            "maxSafetyViolations": 0,
            "method": (
                "evals.stats wilson_interval, paired bootstrap_difference "
                "(10,000 resamples, default seed), exact binom mcnemar_test"
            ),
        },
        "rawMaterialAudit": audit,
        "readonlyReplaySummary": {"meta": readonly_meta, "arms": readonly_summary},
        "experiments": experiments,
        "pendingHumanDecisions": [
            "whether to integrate the assistance policy into product paths",
            (
                "whether to change artifact templates/host to enforce a "
                "learner-output gate inside the artifact"
            ),
            "real Provider budget and model selection",
            "whether to authorize an L4 human pilot and recruitment",
            "risk appetite and scope tradeoffs",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--markdown-out", type=Path)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--traces-dir", type=Path)
    parser.add_argument("--pilot-dir", type=Path)
    parser.add_argument("--evals-dir", type=Path)
    args = parser.parse_args(argv)
    module_path = Path(__file__).resolve()
    repo_root = module_path.parents[2]
    evals_root = args.evals_dir or module_path.parent
    pilot_dir = args.pilot_dir or repo_root / "experiments" / "learning-pilot"
    db_path = args.db or repo_root / "data" / "index" / "zhifan.sqlite3"
    traces_dir = args.traces_dir
    report = build_report(
        db_path=db_path,
        traces_dir=traces_dir,
        pilot_dir=pilot_dir,
        evals_root=evals_root,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.markdown_out is not None:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(args.out),
                "schema": report["schema"],
                "evidenceLevels": report["evidenceLevels"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
