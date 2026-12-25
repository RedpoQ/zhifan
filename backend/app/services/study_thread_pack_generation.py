"""The practice pack's model call: one attempt, plus one feedback retry (#449).

Why this is its own module: ``study_thread_practice_pack`` writes the pack and
sits near its G11 ceiling, while a call policy is a different responsibility
from the persisted shape -- the same split the #438 explainer took for its call
budget (:mod:`app.services.explainer_model_call`).

Why a retry exists: the #438 soak (138 real-model rounds) measured 20 of 116
practice-pack generations (17%) rejected by the pack's own prompt rule. The
reply parsed, the composition was right, and a stem still carried choice
wording ("请选择/下列/选项/哪一项") -- which makes the persisted question
unanswerable once the options are folded away. The service called the model
exactly once, so a non-compliance the model can fix when told became a 503 the
user paid a second model call to retry by hand.

Rules this module keeps:

* **one retry, never a loop.** ``model_budget.PRACTICE_PACK.attempts`` attempts
  are made per request; the count is declared with the budget, not in the caller.
* **the rule travels back.** The second attempt carries the violated rule text
  verbatim (:func:`generation_feedback`); a blind resample would leave the same
  17% in place, because nothing told the model what it got wrong.
* **two failures, two answers.** A reply that breaks a rule twice is reported
  as :data:`RULE_VIOLATION_REASON`, not as the provider-failure sentence: the
  user's next action differs (regenerate vs. retry later vs. configure a model).
* **one model path.** Every attempt goes through the injected ``generate``
  callable, i.e. the single ``model_access.require_client`` path, so a retry is
  accounted exactly like the first call. Nothing here caches or bypasses a call.
* **one conversation per pack.** ``conversation_id`` is a keyword beside the
  snapshot, never a field inside it, and it reaches both attempts: a retry is the
  same pack in the same conversation, not a second session (#520). Which value
  the wire carries stays ``provider_headers.session_id_for``'s judgement.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from app.services import model_budget
from app.services.llm_client import LLMTruncatedError
from app.services.study_thread_common import StudyThreadError

#: ``details.reason`` of "generated twice, still non-compliant". Distinct from
#: the provider failure vocabulary so logs and clients can tell them apart.
RULE_VIOLATION_REASON = "pack_rule_violation"

#: Says what actually happened and what changes next time. The provider failure
#: keeps its own sentence ("模型出题失败，请稍后再试。"), which is a different
#: answer to a different cause.
RULE_VIOLATION_MESSAGE = (
    "模型两次生成的题包仍不符合出题规则，请稍后重新生成。"
)


def generation_feedback(violation: str) -> str:
    """The retry instruction: the rule the first reply broke, verbatim, + the fix.

    Built from the validation owner's own sentence (``normalize_pack``'s
    message), so this module never restates a rule in its own words and cannot
    drift from what was actually checked.
    """
    return (
        f"上一次返回的题包违反了这条规则：{violation.strip()}\n"
        "请按这条规则重新生成整套题包，其它要求不变。"
    )


def _call_model(generate_call: Callable[[], Any]) -> Any:
    """Run one model owner call and map its failures to study-thread codes."""
    try:
        return generate_call()
    except ImportError as exc:  # pragma: no cover - module is owned by this slice
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题暂不可用，请稍后再试。", 503
        ) from exc
    except Exception as exc:  # noqa: BLE001 - map the owner's failure vocabulary
        from app.services.llm_client import LLMClientError
        from app.services.model_access import ModelUnavailable

        if isinstance(exc, ModelUnavailable):
            raise StudyThreadError(
                "MODEL_NOT_CONFIGURED",
                getattr(exc, "message", "还没有可用的模型。"),
                503,
                details={"reason": exc.reason, "settingsPath": exc.settings_path},
            ) from exc
        if isinstance(exc, LLMTruncatedError):
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "题包回复达到输出上限，请缩小练习范围后重试。",
                503,
                details={"reason": "truncated"},
            ) from exc
        if isinstance(exc, LLMClientError):
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "模型出题失败，请稍后再试。",
                503,
                details={"reason": type(exc).__name__},
            ) from exc
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型出题失败，请稍后再试。", 503
        ) from exc


def generate_pack_from_model(
    snapshot: Mapping[str, Any],
    *,
    focus_hint: str | None,
    retry_feedback: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Ask for one raw pack; maps the model owner's failures to study-thread codes.

    ``retry_feedback`` is the violated-rule sentence of a rejected first reply,
    or ``None`` on a first attempt; it only extends the prompt, never replaces
    the snapshot. ``conversation_id`` is the thread's conversation, passed on
    unchanged to the model owner -- this module carries identity, it never
    decides the wire value (#520).
    """

    def call() -> Any:
        from app.services import study_thread_coaching as coaching

        return coaching.generate_structured_pack(
            snapshot,
            focus_hint=focus_hint,
            retry_feedback=retry_feedback,
            conversation_id=conversation_id,
        )

    raw = _call_model(call)
    if not isinstance(raw, dict):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型没有返回可用题包。", 503
        )
    return raw


def generate_retest_variant_from_model(
    snapshot: Mapping[str, Any],
    *,
    focus_hint: str | None,
    retry_feedback: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Ask for one raw retest variant; maps model failures to study-thread codes."""

    def call() -> Any:
        from app.services import study_thread_coaching as coaching

        return coaching.generate_retest_variant(
            snapshot,
            focus_hint=focus_hint,
            retry_feedback=retry_feedback,
            conversation_id=conversation_id,
        )

    raw = _call_model(call)
    if not isinstance(raw, dict):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型没有返回可用复测题。", 503
        )
    return raw


def _rule_violation_error(
    violation: StudyThreadError, attempts: int
) -> StudyThreadError:
    """Re-label a twice-broken reply without inventing a new code or status."""
    return StudyThreadError(
        violation.code,
        RULE_VIOLATION_MESSAGE,
        violation.status,
        details={
            "reason": RULE_VIOLATION_REASON,
            "attempts": attempts,
            "rule": str(violation),
        },
    )


def generate_compliant_pack(
    snapshot: Mapping[str, Any],
    *,
    focus_hint: str | None,
    generate: Callable[..., dict[str, Any]],
    validate: Callable[[Mapping[str, Any]], dict[str, Any]],
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Generate, and regenerate **once** with feedback if a product rule broke.

    ``validate`` is the pack-shape owner's normalizer, injected so this module
    needs no knowledge of the persisted shape. Everything it raises is a rule
    the model's own reply broke (``normalize_pack`` owns those), hence
    retryable; a provider failure is raised by ``generate`` and never reaches
    the retry, so it keeps its own vocabulary.

    ``conversation_id`` reaches both attempts, so the second one is the same
    pack in the same conversation rather than a fresh gateway session (#520).
    """
    try:
        raw = generate(
            snapshot,
            focus_hint=focus_hint,
            retry_feedback=None,
            conversation_id=conversation_id,
        )
    except StudyThreadError as first:
        if not isinstance(first.__cause__, LLMTruncatedError):
            raise
        feedback = "上次输出被截断。请重新生成完整题包，精简题干和解析，省略可选小结。"
    else:
        try:
            return validate(raw)
        except StudyThreadError as first:
            feedback = generation_feedback(str(first))

    raw = generate(
        snapshot,
        focus_hint=focus_hint,
        retry_feedback=feedback,
        conversation_id=conversation_id,
    )
    try:
        return validate(raw)
    except StudyThreadError as second:
        # The attempt count is the PRACTICE_PACK row's, not a local constant: it
        # decides the wait as much as the timeout does (#527).
        raise _rule_violation_error(
            second, model_budget.PRACTICE_PACK.attempts
        ) from second
