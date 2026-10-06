"""Frozen, deliberately small text retrieval adapter; no scorer or policy input."""
from __future__ import annotations

import unicodedata
from typing import Any

INTERPRETATION_VERSION = "zhifan_evidence_interpretation_v1"
APP_CONDITION = {
    "appDeliverySourceExposure": "none_before_submission",
    "appDeliveryAssistance": "none",
}
DELIVERY_FACTS = {
    "version": "zhifan_text_delivery_v1",
    "scope": "current_instrument_delivery",
    "sourceExposure": "none_before_submission",
    "assistance": "none",
    "answerExposure": "none_before_submission",
}


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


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


def retrieval_task(objective: dict) -> dict:
    """Compile a trusted exact-version contract, solely from frozen grounding."""
    import json
    criterion = validate_criterion(json.loads(objective["criterion_json"]))
    sources = json.loads(objective["grounding_snapshot_json"])["sources"]
    if (objective["construct_family"] != "retrieval_access"
            or objective["action_text"] not in {"回忆", "写出", "回忆并写出", "复述"}
            or len(criterion["requiredElements"]) != 1):
        raise ValueError("unsupported retrieval task scope")
    if (not isinstance(sources, list) or not sources
            or len({s["learningUnitId"] for s in sources}) != 1):
        raise ValueError("coverage_unproven")
    material = "\n".join(s["text"] for s in sources)
    if normalize_text(criterion["requiredElements"][0]["acceptedTexts"][0]) != normalize_text(material):
        raise ValueError("coverage_unproven")
    prompt = f"请{objective['action_text']}「{objective['content_text']}」的完整目标文本。请提交一个完整文本回答，不使用释义或部分文本。"
    # Never deliver a prompt containing its own expected response/source text.
    if any(normalize_text(t) in normalize_text(prompt)
           for t in [*criterion["requiredElements"][0]["acceptedTexts"], *(s["text"] for s in sources)]):
        raise ValueError("retrieval prompt exposes accepted response")
    return {
        "interpretationVersion": INTERPRETATION_VERSION,
        "objectiveVersionId": objective["id"],
        "taskScope": "whole_grounded_text_single_lu",
        "prompt": prompt, "responseMode": "text", "criterion": criterion,
        "materialScope": [{"documentId": s["documentId"], "contentRevisionId": s["contentRevisionId"],
                           "learningUnitId": s["learningUnitId"], "chunkId": s["chunkId"],
                           "page": s["pageStart"], "excerpt": s["text"]} for s in sources],
    }
