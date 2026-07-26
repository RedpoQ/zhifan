"""Pre-submit delivery rules for persisted Question rows.

The current rule generator cannot establish that structured options are
semantically neutral.  Every learner therefore receives an independent-text
prompt, while the original Question interaction data remains persisted for
history and later, separately reviewed work.
"""

from __future__ import annotations

def learner_delivery(_question_row: object) -> tuple[str, list[dict[str, str]]]:
    """Return the only pre-submit representation the learner may receive."""
    return "text", []
