"""The one declaration of what a model action may spend, and how long it may take.

Why this module exists (#527): before it, the answer to "how many completion
tokens may this call spend, and how long may it run" lived in five places that
disagreed with each other -- the client default (1200 / 30 s, overridable by
``DEEPSEEK_MAX_TOKENS``), ``model_access._MAX_TOKENS`` (2400, applied to every
path that declared nothing), and three call sites that each wrote their own pair
(6000/120 s for the explainer, 8000/120 s for question generation, 4000/120 s for
the practice pack). The four paths that declared nothing -- grounded AI tasks,
document Q&A, the challenge prompt and response commentary -- therefore got
2400/30 s on the provider path and 1200/30 s on the environment path: the budget
a learner's request received was a fact about wiring, not about the action
(``#518`` named those call sites).

Rules this module keeps:

* **one row per action.** The row is the only place its numbers appear. Call
  sites pass the row (``client.answer_with_context(..., budget=...)``) and the
  frontend's request window is generated from the same table
  (``frontend/src/lib/model-budgets.generated.ts``,
  ``backend/scripts/generate_model_budgets.py``), so an action never has a second copy.
* **a number changes with the run that measured it.** ``evidence`` cites one.
  A row without a measurement keeps the value production already sends.
* **``attempts`` is part of the declaration.** A retry multiplies the time the
  user waits, so the frontend window cannot be derived from ``timeout_seconds``
  alone.
* **the timeout is bounded by the window the caller has.** A route with no
  declared frontend window rides the transport default (60 s, ``#149 R-02``);
  giving it a backend budget longer than that makes the frontend give up while
  the backend keeps working. Raising such a row needs a window in
  ``frontend/src/lib/request-timeouts.ts`` in the same change.
* **reads only, no side effects.** Pure data; importing it never configures
  anything and never touches the database.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Budget:
    """One model action's completion budget, timeout and attempt count."""

    #: Stable identity, also the key of the generated frontend table.
    action: str
    #: Completion tokens the provider may spend on one attempt.
    max_tokens: int
    #: Wall clock allowed for one attempt.
    timeout_seconds: float
    #: Model calls one user request may make. The frontend window covers all of
    #: them plus its own margin.
    attempts: int = 1
    #: Why these numbers; one or two measured facts, never a guess.
    evidence: str = ""

    def __post_init__(self) -> None:
        if not self.action:
            raise ValueError("预算必须有动作名。")
        if self.max_tokens <= 0:
            raise ValueError(f"{self.action}: max_tokens 必须大于 0。")
        if self.timeout_seconds <= 0:
            raise ValueError(f"{self.action}: timeout_seconds 必须大于 0。")
        if self.attempts <= 0:
            raise ValueError(f"{self.action}: attempts 必须大于 0。")

    @property
    def request_seconds(self) -> float:
        """Worst case for one user request: every attempt at full timeout."""

        return self.timeout_seconds * self.attempts


#: Long, structured JSON with a reasoning preamble: the #438 soak measured 6 of
#: 11 explainer replies stopping at ``finish_reason=length`` under the generic
#: 2400 (1518 of those tokens were reasoning before any JSON was emitted), and 17
#: more dying at 30.1 s against a 31.4 s replay of the same prompt.
EXPLAINER = Budget(
    action="explainer",
    attempts=2,
    max_tokens=6000,
    timeout_seconds=120.0,
    evidence=(
        "#438 soak: 6/11 truncated at 2400, 17 calls died at 30.1s vs a 31.4s replay."
    ),
)

#: Up to six questions with their ``source_refs``. #522 measured 3811 and 4975
#: completion tokens on two real runs (2657 / 3936 reasoning); at 2400 the reply
#: stopped at 1272 characters, mid-string, and reached the learner as a bare 502.
#: The same call took 33.9 s and 42.6 s, so 30 s was short by 3.9 s.
QUESTION_GENERATION = Budget(
    action="question_generation",
    attempts=2,
    max_tokens=8000,
    timeout_seconds=120.0,
    evidence=(
        "#522: 3811/4975 completion tokens; 2400 truncated at 1272 chars; "
        "33.9s/42.6s runs."
    ),
)

#: A pack is 3 items with an explanation on every option, and one request may
#: spend two calls: the second carries the rule the first reply broke (#449 soak:
#: 20 of 116 packs, 17%, broke a rule the model can fix when told). A real
#: gateway call already exceeded the 30 s default (503 MODEL_GENERATION_FAILED).
PRACTICE_PACK = Budget(
    action="practice_pack",
    max_tokens=4000,
    timeout_seconds=120.0,
    attempts=2,
    evidence=(
        "#449: 17% of packs broke a rule → one retry; a real call exceeded the 30s "
        "default."
    ),
)

#: The four rows below declared nothing before #527, so the client decided: the
#: provider path sent 2400/30 s, the environment path 1200/30 s. They now declare
#: the value production already sent (2400). The 30 s timeout is kept, not
#: enlarged, because these routes have no declared frontend window and ride the
#: 60 s transport default: a longer backend budget would make the frontend give up
#: while the backend still runs (#149 R-02). Raising one needs a measured run and a
#: window in ``frontend/src/lib/request-timeouts.ts`` in the same change.
CHALLENGE_PROMPT = Budget(
    action="challenge_prompt",
    max_tokens=2400,
    timeout_seconds=30.0,
    evidence=(
        "Inherited from the client default the provider path applied (2400/30s); "
        "no window declared."
    ),
)

RESPONSE_COMMENTARY = Budget(
    action="response_commentary",
    max_tokens=2400,
    timeout_seconds=30.0,
    evidence=(
        "Same inherited 2400/30s as challenge_prompt; no frontend window declared."
    ),
)

AI_LEARNING_TASKS = Budget(
    action="ai_learning_tasks",
    max_tokens=2400,
    timeout_seconds=30.0,
    evidence="Same inherited 2400/30s; #518 named this site as declaring nothing.",
)

DOCUMENT_ANSWER = Budget(
    action="document_answer",
    max_tokens=2400,
    timeout_seconds=30.0,
    evidence="Same inherited 2400/30s; #518 named this site as declaring nothing.",
)

#: One token, one request: the probe asks the endpoint to prove it answers, and
#: the reply is never shown. 15 s because it generates a token; the ``/models``
#: read next to it keeps its own shorter timeout (it is not a model call).
CHAT_PROBE = Budget(
    action="chat_probe",
    max_tokens=1,
    timeout_seconds=15.0,
    evidence=(
        "#173: one-token completion is the only proof a run can talk; the reply is "
        "discarded."
    ),
)


#: Every declared action, in a stable order. The generator
#: (``backend/scripts/generate_model_budgets.py``) and the declaration test iterate this
#: tuple; the frontend table is keyed by :attr:`Budget.action`.
ACTIONS: tuple[Budget, ...] = (
    EXPLAINER,
    QUESTION_GENERATION,
    PRACTICE_PACK,
    CHALLENGE_PROMPT,
    RESPONSE_COMMENTARY,
    AI_LEARNING_TASKS,
    DOCUMENT_ANSWER,
    CHAT_PROBE,
)

#: Lookup by :attr:`Budget.action`, for callers that hold a name rather than a row.
BY_ACTION: dict[str, Budget] = {budget.action: budget for budget in ACTIONS}


__all__ = [
    "ACTIONS",
    "AI_LEARNING_TASKS",
    "BY_ACTION",
    "CHALLENGE_PROMPT",
    "CHAT_PROBE",
    "DOCUMENT_ANSWER",
    "EXPLAINER",
    "PRACTICE_PACK",
    "QUESTION_GENERATION",
    "RESPONSE_COMMENTARY",
    "Budget",
]
