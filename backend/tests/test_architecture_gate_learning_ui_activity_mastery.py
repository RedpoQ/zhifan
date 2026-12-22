"""Architecture gate: activity completion is not a mastery claim.

An Activity ending, a submission accepted or a projection showing
``activity_completed`` says what happened, never that the learner mastered the
concept. Mastery conclusions belong to verification/evidence owners with an
explicit criterion. This rule blocks backend dicts/keyword arguments that turn
activity completion into ``mastered`` / ``mastery: true`` / ``masteryClaim:
'mastered'`` and frontend components that render ``已掌握`` or set a mastery
field from ``completed``.

Static limits: a mastery flag computed in another module and renamed before
use, or rendered as a combination of dynamic pieces, is invisible here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.architecture_gate_support import (
    Violation,
    assert_no_unexpected,
    iter_modules,
    load_baseline,
    parse,
)
from tests.support.architecture_gate_frontend import (
    frontend_files,
    line_for_offset,
    strip_frontend_comments,
)

RULE = "LEARNING-UI-ACTIVITY-MASTERY"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_PREFIXES = (
    "frontend/src/components",
    "frontend/src/pages",
    "frontend/src/lib",
)
_MASTERY_NORMALIZED = frozenset(
    {
        "mastered",
        "mastery",
        "masteryclaim",
        "masterypercent",
        "masteryclaimed",
        "masteredat",
        "singlecorrectismastery",
    }
)
_NEUTRAL_STRINGS = frozenset({"none", "not_claimed", "unknown", "unverified"})
_FRONTEND_MASTERY = re.compile(
    r"(?<![\w$])(masteryClaim|masteryPercent|masteryClaimed|mastery|mastered|masteredAt)"
    r"\s*\??\s*[:=]\s*([^\n,;}]*)"
)
_FRONTEND_MASTERY_ASSIGN = re.compile(
    r"\b(?:const|let|var)\s+(masteryClaim|masteryPercent|masteryClaimed|mastery|mastered|masteredAt)"
    r"\s*=\s*([^\n;]*)"
)
_COMPLETED_WORD = re.compile(r"\bcompleted\b|activity_completed|['\"]完成['\"]")
_MASTERY_LABEL = re.compile(r"['\"`](?:已掌握|完全掌握|已学会)['\"`]")


def _normalize(value: str) -> str:
    return value.replace("_", "").replace("-", "").lower()


def _literal_allowed(key: str, value: ast.AST) -> bool:
    if isinstance(value, ast.Constant):
        if value.value is None or value.value is False:
            return True
        if isinstance(value.value, str):
            if key == "masteryclaim":
                return value.value.strip().lower() == "none"
            return value.value.strip().lower() in _NEUTRAL_STRINGS
        if isinstance(value.value, (int, float)) and not isinstance(value.value, bool):
            return key == "masterypercent" and value.value == 0
        return False
    if isinstance(value, ast.Name) and value.id == "MASTERY_CLAIM_NONE":
        return True
    # A truthful computed mastery value is still a mastery claim unless it is
    # plainly a comparison/flag built from completed/activity_completed.
    return not _mentions_completion(value)


def _mentions_completion(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Constant):
            if isinstance(child.value, str) and child.value in {
                "completed",
                "activity_completed",
                "mastered",
                "已掌握",
            }:
                return True
        if isinstance(child, ast.Name) and child.id in {"completed", "mastered"}:
            return True
        if isinstance(child, ast.Attribute) and child.attr in {"completed", "mastered"}:
            return True
    return False


def _backend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    backend = root / "backend"
    if not (backend / "app").is_dir():
        return violations
    for _, path in iter_modules(backend):
        relative = path.relative_to(root).as_posix()
        tree = parse(path)
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        for node in ast.walk(tree):
            entries: list[tuple[str, ast.AST, int]] = []
            if isinstance(node, ast.Dict):
                for key_node, value_node in zip(node.keys, node.values):
                    if isinstance(key_node, ast.Constant) and isinstance(
                        key_node.value, str
                    ):
                        entries.append(
                            (key_node.value, value_node, getattr(node, "lineno", 1))
                        )
            elif isinstance(node, ast.keyword) and node.arg:
                entries.append((node.arg, node.value, getattr(node, "lineno", 1)))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    keys: list[str] = []
                    if isinstance(target, ast.Name):
                        keys.append(target.id)
                    elif isinstance(target, ast.Attribute):
                        keys.append(target.attr)
                    for key in keys:
                        entries.append((key, node.value, getattr(node, "lineno", 1)))
            for raw_key, value, line in entries:
                key = _normalize(raw_key)
                if key not in _MASTERY_NORMALIZED:
                    continue
                if _literal_allowed(key, value):
                    continue
                owner_node = node
                current: ast.AST | None = owner_node
                owner = "<module>"
                while current is not None:
                    if isinstance(
                        current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                    ):
                        owner = current.name
                        break
                    current = parents.get(current)
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:{line}:{raw_key}",
                        path=relative,
                        line=line,
                        detail=(
                            f"`{raw_key}` in `{owner}` turns activity completion/status into "
                            "a mastery claim; completion is not mastery — keep the mastery "
                            "field neutral and leave mastery conclusions to the verification "
                            "owner (#1177)"
                        ),
                    )
                )
    return violations


def _frontend_value_is_bad(key: str, value: str) -> bool:
    trimmed = value.strip()
    if not trimmed:
        return False
    lowered = trimmed.lower()
    if lowered in {"null", "undefined", "false"}:
        return False
    if lowered in {"'none'", '"none"', "'unknown'", '"unknown"'}:
        return True if key == "masteryclaim" else False
    if _COMPLETED_WORD.search(trimmed):
        return True
    if trimmed in {"true", "'mastered'", '"mastered"', "'已掌握'", '"已掌握"'}:
        return True
    # A number/string literal other than neutral is a mastery claim.
    if re.fullmatch(r"(?:true|false|-?\d+(?:\.\d+)?|'[^']*'|\"[^\"]*\")", trimmed):
        return lowered not in {"0", "false", "null", "undefined"}
    # Identifier/property pass-through (e.g. selection.masteryClaim) is display,
    # not a new claim; comparisons were already caught by completed/literal tests.
    return False


def _frontend_violations(root: Path) -> list[Violation]:
    violations: list[Violation] = []
    for relative, path in frontend_files(root, FRONTEND_PREFIXES):
        if relative.endswith(".d.ts"):
            continue
        stripped = strip_frontend_comments(path.read_text(encoding="utf-8"))
        for pattern in (_FRONTEND_MASTERY, _FRONTEND_MASTERY_ASSIGN):
            for match in pattern.finditer(stripped):
                key = match.group(1)
                value = match.group(2)
                if not _frontend_value_is_bad(_normalize(key), value):
                    continue
                line = line_for_offset(stripped, match.start())
                violations.append(
                    Violation(
                        rule=RULE,
                        key=f"{relative}:{line}:{key}",
                        path=relative,
                        line=line,
                        detail=(
                            f"`{key}` becomes a mastery claim ({value.strip()[:80]!r}); "
                            "activity completion is not mastery — the UI must not render "
                            "or compute mastered from completed (#1177)"
                        ),
                    )
                )
        for match in _MASTERY_LABEL.finditer(stripped):
            line = line_for_offset(stripped, match.start())
            violations.append(
                Violation(
                    rule=RULE,
                    key=f"{relative}:{line}:mastery-label",
                    path=relative,
                    line=line,
                    detail=(
                        "UI text claims `已掌握`; activity completion is not mastery — "
                        "show recorded facts/verification status instead (#1177)"
                    ),
                )
            )
    return violations


def detect_learning_ui_activity_mastery(repository_root: Path) -> list[Violation]:
    return _frontend_violations(repository_root) + _backend_violations(
        repository_root
    )


def test_repository_never_turns_activity_completion_into_mastery() -> None:
    violations = detect_learning_ui_activity_mastery(REPOSITORY_ROOT)
    assert violations == [], "\n".join(v.render() for v in violations)
    assert_no_unexpected(RULE, violations, load_baseline())


def test_frontend_completed_becomes_mastery_fails(tmp_path: Path) -> None:
    view = tmp_path / "frontend/src/components/workspace-host/openui/OpenUIView.tsx"
    view.parent.mkdir(parents=True)
    view.write_text(
        "export function OpenUIView({ activity }) {\n"
        "  const mastered = activity.status === 'completed'\n"
        "  return <span masteryClaim={activity.status === 'completed' ? 'mastered' : 'none'}>"
        "{mastered ? '已掌握' : ''}</span>\n"
        "}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_activity_mastery(tmp_path)
    rendered = "\n".join(v.render() for v in violations)
    assert "frontend/src/components/workspace-host/openui/OpenUIView.tsx:2" in rendered
    assert "mastered" in rendered
    assert "completion is not mastery" in rendered
    assert "已掌握" in rendered


def test_backend_activity_completed_mastery_claim_fails(tmp_path: Path) -> None:
    projection = tmp_path / "backend/app/services/concept_overlay_projection.py"
    projection.parent.mkdir(parents=True)
    projection.write_text(
        "def project(activity):\n"
        "    if activity['status'] == 'completed':\n"
        "        return {'fact': 'activity_completed', 'masteryClaim': 'mastered'}\n"
        "    return {'fact': 'activity_started', 'masteryClaim': 'none'}\n",
        encoding="utf-8",
    )
    violations = detect_learning_ui_activity_mastery(tmp_path)
    assert len(violations) == 1
    violation = violations[0]
    assert violation.path == "backend/app/services/concept_overlay_projection.py"
    assert violation.line == 3
    assert "masteryClaim" in violation.detail
    assert "completion is not mastery" in violation.detail
    assert "project" in violation.detail
