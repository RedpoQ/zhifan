"""The question prompt carries difficulties as text, not as Markdown bullets (#524 O3).

``learning_units.difficulties_json`` stores whatever the extractor kept, and a
bullet line arrives as ``- 区别在于…``. Joined with ``; `` into the ``Difficulties:``
line of the generation prompt, those markers read as formatting the model then
imitates, and blank entries collapse the line into ``;;``.

The clean happens where the prompt is built, once, read-only: existing rows
already hold bullets, and this change must not rewrite the database.
"""

from __future__ import annotations

import json

from app.services.question_llm_service import (
    LLMContextChunk,
    generate_question_candidates_with_llm,
)


class _RecordingClient:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        self.prompts.append(question)
        return json.dumps({"questions": []}, ensure_ascii=False)


def _prompt(difficulties: list[str]) -> str:
    client = _RecordingClient()
    generate_question_candidates_with_llm(
        learning_unit_title="学习单元 01 · 运动学基础",
        learning_unit_summary="介绍位移与路程的区别。",
        key_points=["位移是矢量。"],
        difficulties=difficulties,
        chunks=[
            LLMContextChunk(
                chunk_id="doc-1-chunk-0001",
                page=1,
                content="位移是矢量，路程是标量。",
            )
        ],
        source_refs=[
            {
                "page": 1,
                "excerpt": "位移是矢量，路程是标量。",
                "chunkId": "doc-1-chunk-0001",
            }
        ],
        llm_client=client,  # type: ignore[arg-type]
        max_questions=1,
    )
    assert client.prompts, "the client was never called"
    return client.prompts[0]


def _difficulties_line(prompt: str) -> str:
    return next(
        line for line in prompt.splitlines() if line.startswith("Difficulties:")
    )


def test_bullet_markers_and_blank_entries_are_removed() -> None:
    prompt = _prompt(
        [
            "- 位移与路程的区别容易混淆",
            "* 注意单位换算",
            "",
            "   ",
            "难点：矢量方向",
        ]
    )

    line = _difficulties_line(prompt)
    assert line == "Difficulties: 位移与路程的区别容易混淆; 注意单位换算; 难点：矢量方向"
    # No segment may read as a list item, and no empty segment may survive.
    segments = line.removeprefix("Difficulties: ").split("; ")
    assert all(segment.strip() for segment in segments)
    assert not any(segment.startswith(("-", "*")) for segment in segments)


def test_multiline_entry_is_flattened_into_clean_segments() -> None:
    prompt = _prompt(["- 甲：矢量\n- 乙：标量", "*   "])

    line = _difficulties_line(prompt)
    assert line == "Difficulties: 甲：矢量; 乙：标量"


def test_no_difficulties_keeps_the_existing_placeholder() -> None:
    prompt = _prompt(["", "- "])

    assert _difficulties_line(prompt) == "Difficulties: 无"
