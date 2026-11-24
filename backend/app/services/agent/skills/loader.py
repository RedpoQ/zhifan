"""Read one built-in skill body. Packaged data, no filesystem discovery.

Why a loader instead of a Python string: the prose is long, it changes for
teaching reasons rather than code reasons, and keeping it in ``.md`` lets the same
text be reviewed like a prompt instead of like a constant. The directory is inside
the package, so a body can only come from what shipped.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.services.agent.skills.catalog import CATALOG, SkillSpec, spec_for

BODY_DIR = Path(__file__).resolve().parent


class SkillBodyUnavailable(LookupError):
    """A catalog entry exists but its body is missing or empty."""


@lru_cache(maxsize=None)
def skill_body(skill_id: str) -> str:
    """The body text of one built-in skill.

    Cached because the text is immutable for the life of the process: a body that
    could change mid-run would make the recorded route version a lie.
    """

    spec = spec_for(skill_id)
    path = (BODY_DIR / spec.body).resolve()
    if path.parent != BODY_DIR:
        raise SkillBodyUnavailable(f"skill body outside product directory: {spec.id}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - packaging error, not a runtime branch
        raise SkillBodyUnavailable(f"skill body missing: {path.name}") from exc
    body = text.strip()
    if not body:
        raise SkillBodyUnavailable(f"skill body empty: {path.name}")
    return body


def resolved_body(skill_id: str) -> tuple[SkillSpec, str]:
    """Spec and body together, so callers cannot mix versions."""

    return spec_for(skill_id), skill_body(skill_id)


def catalog_versions() -> dict[str, str]:
    """Every id with the version whose body this process would load."""

    return {skill_id: spec.version for skill_id, spec in CATALOG.items()}


__all__ = [
    "BODY_DIR", "SkillBodyUnavailable", "catalog_versions", "resolved_body", "skill_body",
]
