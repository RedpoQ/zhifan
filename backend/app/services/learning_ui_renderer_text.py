"""The text renderer's content, measured by the owner that already measures it.

Why this module is separate from :mod:`app.services.learning_ui_renderer`: the
renderer module owns the four-renderer identity, selection and restore model and
sits at the file-size ceiling, while the text fallback is a leaf that only talks to
:mod:`app.services.explainer_fallback`. Splitting it keeps both modules under
the ceiling without dropping a check.

What it owns: nothing about *how* text completeness is decided. The blocks come
from ``build_fallback_blocks``, the measured text comes from the same function
``apply_fallback_fields`` measures (``answer_fallback_text``: the summary and
the steps, and **not** the text alternative), and the verdict comes from
``assess_fallback_completeness``. This module used to compose the measured text
itself by joining the markdown blocks, which dropped the step points and counted
the text alternative as if it were the answer: a fallback whose own steps said
"顶点在原点" scored as missing that concept, and an answer whose summary did not
carry a concept passed on the strength of its alternative. Both were a second
rule for "which text counts"; calling the owner removes the second rule.

The one thing this module adds is the refusal to measure nothing: with neither
concepts nor a text alternative the owner answers ``text_alternative:missing``,
which means "nobody said what to keep" rather than "the text lost content".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.services.explainer_fallback import (
    answer_fallback_text,
    assess_fallback_completeness,
    build_fallback_blocks,
)

VERDICT_KEYS: tuple[str, ...] = (
    "complete",
    "recall",
    "threshold",
    "diagnostic",
    "missingConcepts",
)


class LearningUIRendererError(ValueError):
    """A renderer selection outside the closed renderer contract."""


@dataclass(frozen=True, slots=True)
class TextFallback:
    """Text blocks plus the completeness verdict of their owner, unchanged."""

    blocks: tuple[Mapping[str, Any], ...]
    completeness: Mapping[str, Any]
    text_alternative: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.blocks, tuple) or not self.blocks:
            raise LearningUIRendererError("text fallback must carry at least one block")
        for block in self.blocks:
            if not isinstance(block, Mapping):
                raise LearningUIRendererError("text fallback blocks must be mappings")
        if not isinstance(self.completeness, Mapping):
            raise LearningUIRendererError("text fallback needs the owner's verdict")
        for key in VERDICT_KEYS:
            if key not in self.completeness:
                raise LearningUIRendererError(
                    f"text fallback verdict is missing the owner's {key}"
                )
        if self.text_alternative is not None and not isinstance(
            self.text_alternative, str
        ):
            raise LearningUIRendererError("text alternative must be a string or None")

    @property
    def complete(self) -> bool:
        return self.completeness["complete"] is True

    @property
    def diagnostic(self) -> str:
        return str(self.completeness["diagnostic"])

    def document(self) -> dict[str, Any]:
        return {
            "blocks": [dict(block) for block in self.blocks],
            "complete": self.complete,
            "recall": self.completeness["recall"],
            "threshold": self.completeness["threshold"],
            "diagnostic": self.diagnostic,
            "missingConcepts": list(self.completeness["missingConcepts"]),
            "textAlternative": self.text_alternative,
        }


def _points(points: Any) -> list[str]:
    if isinstance(points, (str, bytes)) or not isinstance(points, Sequence):
        raise LearningUIRendererError("text fallback points must be a sequence")
    collected: list[str] = []
    for point in points:
        if not isinstance(point, str):
            raise LearningUIRendererError("text fallback points must be strings")
        collected.append(point)
    return collected


def text_fallback(
    summary_markdown: str,
    points: Sequence[str],
    *,
    text_alternative: str | None = None,
    required_concepts: Sequence[str] | None = None,
) -> TextFallback:
    """The text renderer's content and its completeness, both from their owners.

    ``build_fallback_blocks`` decides the blocks, ``answer_fallback_text``
    decides which of those words count as the fallback text (summary and steps,
    never the text alternative), and ``assess_fallback_completeness`` decides
    whether that text still carries the explanation's concepts. A caller has to
    give the owner something to measure — the model's own text alternative, or
    the concepts the visual would have shown — because with neither the owner's
    answer means "nobody said what to keep".
    """

    if not isinstance(summary_markdown, str):
        raise LearningUIRendererError("text fallback needs a summary string")
    if text_alternative is not None and not isinstance(text_alternative, str):
        raise LearningUIRendererError("text alternative must be a string or None")
    if required_concepts is None and not text_alternative:
        raise LearningUIRendererError(
            "text fallback needs concepts or a text alternative to measure"
        )
    collected = _points(points)
    blocks = build_fallback_blocks(
        summary_markdown, collected, text_alternative=text_alternative
    )
    measured = answer_fallback_text(
        {
            "summaryMarkdown": summary_markdown,
            "steps": [{"text": point} for point in collected],
        }
    )
    completeness = assess_fallback_completeness(
        measured,
        text_alternative=text_alternative,
        required_concepts=required_concepts,
    )
    return TextFallback(
        blocks=tuple(blocks),
        completeness=completeness,
        text_alternative=text_alternative,
    )


__all__ = [
    "VERDICT_KEYS",
    "LearningUIRendererError",
    "TextFallback",
    "text_fallback",
]
