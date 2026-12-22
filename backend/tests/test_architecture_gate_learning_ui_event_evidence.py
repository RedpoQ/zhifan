"""Architecture gate: Learning UI events never write Evidence directly.

A learner click is an observation, not evidence. The only accepted path is:

1. the OpenUI host calls the artifact client's ``submitArtifactAnswer``, which
   posts to ``POST /api/artifacts/{id}/submissions``;
2. ``artifact_service.submit_artifact_answer`` writes the observation through
   ``activity_service.record_observation`` (the activity/observation owner);
3. only after that committed observation may ``artifact_followup_service``
   ask ``answer_service.submit_answer`` for the verdict/weakness follow-up.

A renderer component reaching ``fetch`` / ``getTransport`` / goals-or-objectives
clients, an API handler writing observations itself, or the submission path
calling the answer/evidence writer before the observation owner is the repeated
regression this rule blocks.

Static limits: runtime URL concatenation and a helper that hides a network call
behind an unrelated module name are invisible here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    load_baseline,
    parse,
)
from tests.support.architecture_gate_frontend import (
    frontend_files,
    line_for_offset,
    strip_frontend_comments,
)

RULE = "LEARNING-UI-EVENT-EVIDENCE"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PREFIXES = (
    "frontend/src/components/workspace-host/openui",
    "frontend/src/components/layout/openui-host.ts",
    "frontend/src/lib/workspace/openui",
    "frontend/src/lib/workspace/explainer-artifact.ts",
    "frontend/src/components/workspace-host/ExplainerView.tsx",
    "frontend/src/components/workspace-host/ExplainerSandboxFrame.tsx",
    "frontend/src/components/study-thread/ThreadExplainPane.tsx",
)
_FORBIDDEN_NETWORK = re.compile(
    r"\bfetch\s*\(|\bgetTransport\s*\(|\bXMLHttpRequest\b|"
    r"\bfrom\s+['\"]@?/?lib/(?:api|transport)['\"]"
)
_FORBIDDEN_EVIDENCE_WRITE = re.compile(
    r"\b(?:record|write|submit|save|create|add|link|update)Evidence\b|"
    r"\b(?:linkGoalEvidence|recordGoalEvidence)\b|"
    r"\bfrom\s+['\"]@?/?lib/clients/(?:objectives|goals|evidence|recall)['\"]|"
    r"['\"][^'\"\n]*/api/(?:objectives|goals|evidence|recall)[^'\"\n]*['\"]|"
    r"['\"][^'\"\n]*/evidence(?:[/?'\"`]|$)"
)
_UI_PATH_FILES = (
    "backend/app/services/artifact_service.py",
    "backend/app/services/artifact_revision_service.py",
    "backend/app/services/artifact_followup_service.py",
    "backend/app/api/artifacts.py",
)
_ALLOWED_FOLLOWUP = "backend/app/services/artifact_followup_service.py"
_DML_RE = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+[\"'`]?"
    r"(learning_observations|answer_attempts|weakness_items|evidence\w*)",
    re.IGNORECASE,
)
_FORBIDDEN_SUBMIT_CALLS = (
    "submit_answer",
    "record_hint_only_evidence",
    "write_evidence",
    "record_evidence",
    "insert_observation",
    "create_observation",
    "record_external_learning",
)


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, path in frontend_files(root, FRONTEND_PREFIXES):
        if relative.endswith(".d.ts"):
            continue
        stripped = strip_frontend_comments(path.read_text(encoding="utf-8"))
        for pattern, kind, detail in (
            (
                _FORBIDDEN_NETWORK,
                "network",
                "UI event component reaches the network/transport directly; a Learning UI "
                "event must submit through the artifact client "
                "(frontend/src/lib/clients/artifacts.ts submitArtifactAnswer) and the "
                "observation owner, never write Evidence itself (#1177)",
            ),
            (
                _FORBIDDEN_EVIDENCE_WRITE,
                "evidence",
                "UI event component references an Evidence/goal/objective write; UI events "
                "may only create an observation through the artifact submission path, "
                "not write Evidence (#1177)",
            ),
        ):
            for match in pattern.finditer(stripped):
                line = line_for_offset(stripped, match.start())
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:{line}:{kind}",
                        path=relative,
                        line=line,
                        detail=(
                            f"{detail}; offending token `{match.group(0)[:80]}`"
                        ),
                    )
                )
    return violations


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _function(tree: ast.AST, name: str) -> ast.FunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _calls(node: ast.AST) -> set[str]:
    result: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            name = _call_name(child.func)
            if name is not None:
                result.add(name)
    return result


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative in _UI_PATH_FILES:
        path = root / relative
        if not path.is_file():
            continue
        tree = parse(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if _DML_RE.search(node.value):
                    line = getattr(node, "lineno", 1)
                    violations.append(
                        Violation(
                            rule=RULE,
                            key=f"{relative}:{line}:dml",
                            path=relative,
                            line=line,
                            detail=(
                                "submission path contains direct DML against an evidence/"
                                "observation table; UI events must call the observation "
                                "owner (activity_service.record_observation) after the "
                                "accepted submission (#1177)"
                            ),
                        )
                    )
        if relative == "backend/app/services/artifact_service.py":
            submit = _function(tree, "submit_artifact_answer")
            if submit is not None:
                called = _calls(submit)
                if "record_observation" not in called:
                    violations.append(
                        Violation(
                            rule=RULE,
                            key=f"{relative}:{submit.lineno}:no-observation",
                            path=relative,
                            line=submit.lineno,
                            detail=(
                                "submit_artifact_answer does not call "
                                "activity_service.record_observation; the UI submission "
                                "must record an observation through its owner before any "
                                "verdict/evidence follow-up (#1177)"
                            ),
                        )
                    )
                for name in sorted(called & set(_FORBIDDEN_SUBMIT_CALLS)):
                    if name == "submit_answer" and relative == _ALLOWED_FOLLOWUP:
                        continue
                    line = getattr(submit, "lineno", 1)
                    violations.append(
                        Violation(
                            rule=RULE,
                            key=f"{relative}:{line}:direct-{name}",
                            path=relative,
                            line=line,
                            detail=(
                                f"submit_artifact_answer calls `{name}` directly; a UI event "
                                "must not write Evidence/answer state; record the observation "
                                "through activity_service and leave verdicts to the follow-up "
                                "owner (#1177)"
                            ),
                        )
                    )
    return violations


def detect_learning_ui_event_evidence(repository_root: Path) -> list[Violation]:
    return _frontend_violations(repository_root) + _backend_violations(
        repository_root
    )


def test_repository_ui_events_never_write_evidence_directly() -> None:
    violations = detect_learning_ui_event_evidence(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_frontend_event_fetch_and_evidence_write_fail(tmp_path: Path) -> None:
    view = tmp_path / "frontend/src/components/workspace-host/openui/OpenUIView.tsx"
    view.parent.mkdir(parents=True)
    view.write_text(
        "export function OpenUIView() {\n"
        "  async function onSubmit() {\n"
        "    await fetch('/api/objectives/obj1/evidence', { method: 'POST' })\n"
        "  }\n"
        "  return <button onClick={onSubmit}>提交</button>\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_event_evidence(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "frontend/src/components/workspace-host/openui/OpenUIView.tsx:3" in rendered
    assert "observation" in rendered
    assert "Evidence" in rendered


def test_submission_path_direct_dml_and_answer_write_fail(tmp_path: Path) -> None:
    service = tmp_path / "backend/app/services/artifact_service.py"
    service.parent.mkdir(parents=True)
    service.write_text(
        "def submit_artifact_answer(artifact_id, expected_revision, component_id, answer, "
        "hint_used, submitted_at, db_path):\n"
        "    conn.execute('INSERT INTO learning_observations (id) VALUES (?)', ('o1',))\n"
        "    return answer_service.submit_answer(answer=answer, db_path=db_path)\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_event_evidence(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "backend/app/services/artifact_service.py:2" in rendered
    assert "activity_service.record_observation" in rendered
    assert "backend/app/services/artifact_service.py:1" in rendered
    assert "record_observation" in rendered
    assert "submit_answer" in rendered
