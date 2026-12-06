"""Frozen, deliberately small text retrieval adapter; no scorer or policy input."""
from __future__ import annotations

import json
import unicodedata
from typing import Any

INTERPRETATION_VERSION = "zhifan_evidence_interpretation_v1"
# Same bounded-instrument limit as Objective grounding
# (``goal_objective_service.MAX_GROUNDING_TEXT_CHARS``); the two must stay equal,
# which ``test_criterion_text_instrument`` pins. It is restated here because this
# adapter is the lower layer and importing the Objective service would close an
# import cycle.
MAX_CRITERION_TEXT_CHARS = 16_000
# Coverage dimension per task scope. One profile declares exactly the dimension
# its instrument really executes; no scope borrows another's dimension.
DIMENSION_BY_TASK_SCOPE = {
    "whole_grounded_text_single_lu": "whole_contract",
    "frozen_criterion_text": "criterion_text_contract",
    "whole_grounded_text_material_set": "material_set_contract",
}
RETRIEVAL_ACTIONS = {"回忆", "写出", "回忆并写出", "复述"}
APP_CONDITION = {
    "appDeliverySourceExposure": "none_before_submission",
    "appDeliveryAssistance": "none",
}


def condition_mismatches(condition: object) -> list[str]:
    """Keys on which ``condition`` departs from the one contract the app delivers.

    This is the only implementation of "is this delivery condition supported".
    A condition is supported exactly when it names every delivered key and no
    other, each with the delivered value: a subset silently weakens the evidence
    a claim rests on, and an unknown key names a delivery fact nothing observes.

    Returns the offending keys in sorted order so the caller can name them; an
    empty list means supported. A non-object is reported as every delivered key,
    because no key is present.
    """
    if not isinstance(condition, dict):
        return sorted(APP_CONDITION)
    return sorted(
        key
        for key in set(condition) | set(APP_CONDITION)
        if key not in condition
        or key not in APP_CONDITION
        or condition[key] != APP_CONDITION[key]
    )


def is_app_condition(condition: object) -> bool:
    return not condition_mismatches(condition)

DELIVERY_FACTS = {
    "version": "zhifan_text_delivery_v1",
    "scope": "current_instrument_delivery",
    "sourceExposure": "none_before_submission",
    "assistance": "none",
    "answerExposure": "none_before_submission",
}


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


#: An excerpt shorter than this cannot locate one chunk unambiguously.
MIN_EXCERPT_CHARS = 6
#: Characters the stored canonical excerpt keeps from the head of a chunk.
CANONICAL_EXCERPT_CHARS = 150


def canonical_chunk_excerpt(content: str) -> str:
    """The one stored excerpt form for a whole chunk."""
    excerpt = content[:CANONICAL_EXCERPT_CHARS].replace("\n", " ").strip()
    if len(content) > CANONICAL_EXCERPT_CHARS:
        excerpt += "..."
    return excerpt


def is_unique_literal_excerpt(content: object, excerpt: object) -> bool:
    """True only when ``excerpt`` is written exactly once in ``content``."""
    if not isinstance(content, str) or not isinstance(excerpt, str):
        return False
    if (
        len(excerpt) < MIN_EXCERPT_CHARS
        or excerpt != excerpt.strip()
        or "..." in excerpt
        or "…" in excerpt
    ):
        return False
    return content.count(excerpt) == 1


def source_ref_parts(
    ref: object, *, require_canonical_excerpt: bool = True,
) -> tuple[str, int, str] | None:
    """Return a material locator only when its primitive fields are strict.

    ``require_canonical_excerpt=False`` still rejects a missing, empty or
    non-string excerpt but leaves its canonical form to :func:`locates_material`,
    which is how admission accepts material text carrying its own whitespace.
    """

    if not isinstance(ref, dict):
        return None
    chunk_id = ref.get("chunkId")
    page = ref.get("page")
    excerpt = ref.get("excerpt")
    if not isinstance(chunk_id, str) or not chunk_id or chunk_id != chunk_id.strip():
        return None
    if type(page) is not int:
        return None
    if not isinstance(excerpt, str) or not excerpt:
        return None
    if require_canonical_excerpt and excerpt != excerpt.strip():
        return None
    return chunk_id, page, excerpt


def locates_material(content: str, excerpt: str) -> bool:
    """The one rule for "this excerpt really is this material" (#497).

    Three written forms locate a chunk: its text verbatim (whatever whitespace
    the uploaded file carried), a snippet the source contains exactly once, or
    the stored canonical excerpt. Everything else - padding the material does
    not have, a paraphrase, an elided ``...`` quote - is not the material.
    """
    return (
        excerpt == content
        or is_unique_literal_excerpt(content, excerpt)
        or excerpt == canonical_chunk_excerpt(content)
    )


def validate_criterion(value: Any) -> dict:
    if (not isinstance(value, dict)
            or set(value) != {"type", "responseMode", "requiredElements", "completion"}
            or value["type"] != "retrieval_text_set_v1"
            or value["responseMode"] != "text"
            or value["completion"] != "all_required"
            or not isinstance(value["requiredElements"], list) or not value["requiredElements"]):
        raise ValueError("unsupported retrieval criterion")
    seen = set()
    for element in value["requiredElements"]:
        if (not isinstance(element, dict) or set(element) != {"id", "acceptedTexts"}
                or not isinstance(element["id"], str) or not element["id"].strip()
                or element["id"] in seen
                or not isinstance(element["acceptedTexts"], list) or not element["acceptedTexts"]
                or any(not isinstance(t, str) or not normalize_text(t) for t in element["acceptedTexts"])):
            raise ValueError("malformed retrieval element")
        seen.add(element["id"])
    return value


def evaluate_text(response: str, criterion: dict) -> str:
    validate_criterion(criterion)
    # A single unstructured text response cannot expose independently attributable
    # elements. Do not invent a delimiter parser or partial matching rule.
    if len(criterion["requiredElements"]) != 1:
        return "unjudgeable"
    accepted = criterion["requiredElements"][0]["acceptedTexts"]
    return "satisfied" if normalize_text(response) in {normalize_text(t) for t in accepted} else "not_met"


def material_free_grounding(grounding: Any) -> bool:
    """The frozen snapshot says, in so many words, that no material is involved."""
    return (isinstance(grounding, dict) and grounding.get("sourceMode") == "no_material"
            and grounding.get("sources") == [])


def _prompt(objective: dict, *, target: str) -> str:
    return (f"请{objective['action_text']}「{objective['content_text']}」的{target}。"
            "请提交一个完整文本回答，不使用释义或部分文本。")


def _criterion_text_task(objective: dict, grounding: dict, criterion: dict) -> dict:
    """A material-free Objective: the frozen criterion text *is* the whole target."""
    if grounding.get("sourceMode") != "no_material" or grounding.get("sources") != []:
        raise ValueError("coverage_unproven")
    accepted = criterion["requiredElements"][0]["acceptedTexts"]
    if len(normalize_text(accepted[0])) > MAX_CRITERION_TEXT_CHARS:
        # Bounded instrument: reject, never truncate the frozen criterion.
        raise ValueError("criterion text exceeds the bounded instrument scope")
    prompt = _prompt(objective, target="冻结判据文本")
    if any(normalize_text(t) in normalize_text(prompt) for t in accepted):
        raise ValueError("retrieval prompt exposes accepted response")
    return {
        "interpretationVersion": INTERPRETATION_VERSION,
        "objectiveVersionId": objective["id"],
        "taskScope": "frozen_criterion_text",
        "prompt": prompt, "responseMode": "text", "criterion": criterion,
        "materialScope": [],
    }


def _material_task(objective: dict, sources: list, criterion: dict) -> dict:
    """One bounded material set, with every source keeping its own identity."""
    if any(not isinstance(s, dict) or any(not isinstance(s.get(k), str) or not s[k] for k in (
        "documentId", "contentRevisionId", "learningUnitId", "chunkId", "text",
    )) for s in sources):
        raise ValueError("coverage_unproven")
    material = "\n".join(s["text"] for s in sources)
    if len(normalize_text(material)) > MAX_CRITERION_TEXT_CHARS:
        raise ValueError("material set exceeds the bounded instrument scope")
    if normalize_text(criterion["requiredElements"][0]["acceptedTexts"][0]) != normalize_text(material):
        raise ValueError("coverage_unproven")
    single = len({s["learningUnitId"] for s in sources}) == 1
    prompt = _prompt(objective, target="完整目标文本")
    # Never deliver a prompt containing its own expected response/source text.
    if any(normalize_text(t) in normalize_text(prompt)
           for t in [*criterion["requiredElements"][0]["acceptedTexts"], *(s["text"] for s in sources)]):
        raise ValueError("retrieval prompt exposes accepted response")
    return {
        "interpretationVersion": INTERPRETATION_VERSION,
        "objectiveVersionId": objective["id"],
        "taskScope": ("whole_grounded_text_single_lu" if single
                      else "whole_grounded_text_material_set"),
        "prompt": prompt, "responseMode": "text", "criterion": criterion,
        "materialScope": [{"documentId": s["documentId"], "contentRevisionId": s["contentRevisionId"],
                           "learningUnitId": s["learningUnitId"], "chunkId": s["chunkId"],
                           "page": s["pageStart"], "excerpt": s["text"]} for s in sources],
    }


def retrieval_task(objective: dict) -> dict:
    """Compile a trusted exact-version contract, solely from frozen grounding."""
    criterion = validate_criterion(json.loads(objective["criterion_json"]))
    grounding = json.loads(objective["grounding_snapshot_json"])
    sources = grounding["sources"]
    if (objective["construct_family"] != "retrieval_access"
            or objective["action_text"] not in RETRIEVAL_ACTIONS
            or len(criterion["requiredElements"]) != 1):
        raise ValueError("unsupported retrieval task scope")
    if not isinstance(sources, list):
        raise ValueError("coverage_unproven")
    if not sources:
        return _criterion_text_task(objective, grounding, criterion)
    return _material_task(objective, sources, criterion)


def claim_scope(objective: dict, task: dict) -> dict:
    """The one bounded scope every reader compares against exactly."""
    return {
        "objectiveVersionId": objective["id"], "taskScope": task["taskScope"],
        "condition": json.loads(objective["condition_json"]),
        "observationScope": "current_instrument_delivery",
        "criterionType": "retrieval_text_set_v1",
    }
