"""BA-2: interactive chapter explainer — generation, cache, safety and persistence.

Two layers are exercised here:

* the *model seam*: first generation and explicit regenerate call the model;
  cache hits make no call; ``force_interactive`` upgrades a static cache; a model
  failure never writes a stand-in artifact — with no cache it is reported as
  ``MODEL_NOT_CONFIGURED`` (or ``PROVIDER_REQUEST_FAILED``) and the artifact
  count stays 0, with a cache the old row is kept;
* the *provenance seam* (#391): a row written by an older build with
  ``provenance="deterministic_fallback"`` stays readable with its real
  provenance, and it is never served as a formal cache hit;
* the *defence logic* of :func:`validate_interactive_html`: external resources,
  network/cookie/parent-overreach script, and unsafe CSS are refused, while the
  frozen trusted template output is accepted. Acceptance crafts only *defence*
  cases (reject obvious dangerous input), never evasion payloads.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tests.support.database_bytes import checkpointed_bytes

from app.services import artifact_service
from app.services import explainer_document
from app.services import interactive_explainer_service as explainer
from app.services import model_access
from app.services import model_budget
from app.services import provider_headers
from app.services.explainer_demo_contract import DEMO_CAPABILITY_VERSION, PARAM_READOUTS
from app.services.explainer_demo_templates import render_mechanism_html, render_param_html
from app.storage import database, init_database

DOC_ID = "doc-explainer"
UNIT_ID = "doc-explainer-rev1-lu-0001"
UNIT_TITLE = "二分查找的边界"
UNIT_SUMMARY = "在有序数组里反复取中点并缩小范围。"
UNIT_KEY_POINTS = ["取中点比较", "边界随比较结果变化", "范围每次减半"]
UNIT_SOURCE_REFS = [{"page": 3, "excerpt": "比较中点后缩小到左半或右半", "chunkId": "chunk-1"}]

INTERACTIVE_RESPONSE = {
    "title": "二分查找的边界",
    "summaryMarkdown": "## 二分查找的边界\n\n取中点比较，按结果缩小范围 [原文 p.3]。",
    "complexity": "interactive",
    "steps": [
        {"label": "取中点", "text": "计算区间中点。", "page": 3},
        {"label": "比较", "text": "目标与中点比较。", "page": 3},
        {"label": "缩小", "text": "区间减半。", "page": 3},
    ],
}

#: The same answer, now naming the passage it quotes plus one it invents (#519).
#: The quoted sentence is also in the answer's own body, which is what makes it a
#: citation of *this* explanation and not just of the chapter.
CITED_RESPONSE = {
    **INTERACTIVE_RESPONSE,
    "summaryMarkdown": (
        "## 二分查找的边界\n\n比较中点后缩小到左半或右半 [原文 p.3]：每次比较把范围减半。"
    ),
    "citations": [
        {"chunkId": "chunk-1", "page": 3, "excerpt": "比较中点后缩小到左半或右半"},
        {"chunkId": "chunk-made-up", "page": 9, "excerpt": "资料里没有这句话"},
    ],
}

#: The same real chunk and the same real sentence, in an answer that never shows
#: it. Every material-side check passes; the reader still cannot find the quote
#: (#519 review).
UNCITED_RESPONSE = {
    **INTERACTIVE_RESPONSE,
    "citations": [{"chunkId": "chunk-1", "page": 3, "excerpt": "比较中点后缩小到左半或右半"}],
}

STATIC_RESPONSE = {
    "title": "术语定义",
    "summaryMarkdown": "## 术语定义\n\n这是一个概念 [原文 p.2]。",
    "complexity": "static_card",
    "steps": [
        {"label": "定义", "text": "术语的含义。", "page": 2},
    ],
}

#: The 0f4a22e4 frozen script (canonical snapshot message only). Kept verbatim so
#: the legacy-cache projection is tested against the real shipped bytes.
OLD_EXECUTABLE_SCRIPT = """(function () {
  "use strict";
  var node = document.getElementById("explainer-data");
  if (!node) { return; }
  var data = JSON.parse(node.textContent);
  var slider = document.getElementById("step");
  var stepLabel = document.getElementById("step-label");
  var panelTitle = document.getElementById("panel-title");
  var panelText = document.getElementById("panel-text");
  var panelPage = document.getElementById("panel-page");

  function render() {
    var index = Number(slider.value) - 1;
    var step = data.steps[index];
    stepLabel.textContent = (index + 1) + " / " + data.steps.length;
    panelTitle.textContent = step.label;
    panelText.textContent = step.text;
    panelPage.textContent = step.page === null ? "" : "原文 p." + step.page;
  }

  slider.addEventListener("input", render);

  document.getElementById("title").textContent = data.title;
  document.getElementById("summary").textContent = data.summary;

  function fill(template, values) {
    return template.replace(/\\{(\\w+)\\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : "";
    });
  }

  function reportHeight() {
    window.parent.postMessage(
      { type: "zhifan:explainer-height", height: document.body.scrollHeight },
      "*"
    );
  }

  document.getElementById("snapshot").addEventListener("click", function () {
    var index = Number(slider.value) - 1;
    var step = data.steps[index];
    var markdown = fill(data.snapshotTemplate, {
      title: data.title,
      step: index + 1,
      total: data.steps.length,
      label: step.label,
      text: step.text
    });
    window.parent.postMessage(
      {
        type: "zhifan:explainer-snapshot",
        snapshot: {
          step: index + 1,
          total: data.steps.length,
          label: step.label,
          text: step.text,
          page: step.page,
          markdown: markdown
        }
      },
      "*"
    );
  });

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  render();
  reportHeight();
})();
"""

OLD_EXECUTABLE_SCRIPT_SHA256 = "c0de6c81e7944498621bdc8c0fe258c289dff05e5308100b62991742f0da949a"

#: Exact frozen legacy bytes (copied from base 842bfd98) used to prove cached rows
#: still pass the trust gate and projection instead of trusting hand-typed hashes.
_EXPLAINER_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "explainer"


def _legacy_fixture(name: str) -> str:
    return (_EXPLAINER_FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    _insert_unit(path)
    return path


def _insert_unit(path: Path) -> None:
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_ID, "资料", "资料.md", "/tmp/资料.md", 5, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_ID,
                DOC_ID,
                UNIT_TITLE,
                UNIT_SUMMARY,
                json.dumps(UNIT_KEY_POINTS, ensure_ascii=False),
                json.dumps(["边界容易写错"], ensure_ascii=False),
                json.dumps(UNIT_SOURCE_REFS, ensure_ascii=False),
                "rev1",
                "active",
                "t",
                "t",
            ),
        )
        # The chunk the unit's own source refs point at. Added with #519: a
        # citation can only be verified against the chunk row it names.
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?, ?, 3, 3, ?, ?, 20, 't')",
            ("chunk-1", DOC_ID, UNIT_TITLE, "比较中点后缩小到左半或右半。取中点是唯一的一步。"),
        )


class FakeModel:
    """Scripted model: dict answers, or an exception to raise, in order.

    An ``Exception`` entry is what lets a test reproduce a provider that kills
    the richer attempt (the measured 502 in #518's real run) without any network.
    """

    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        self.calls.append((question, context))
        response = self.responses.pop(0) if self.responses else self.responses[-1]
        if isinstance(response, BaseException):
            raise response
        return json.dumps(response, ensure_ascii=False)


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[object]) -> FakeModel:
    model = FakeModel(responses)
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=model, provenance="fake"),
    )
    return model


def _refuse_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(**_kwargs) -> None:
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _raise)


def _explainer_row_count(path: Path) -> int:
    """How many explainer artifacts exist in the database right now."""
    with database.readonly_connection(path) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE renderer_kind = 'interactive_html'"
        ).fetchone()[0]


def _store_legacy_fallback_row(db_path: Path) -> dict:
    """Write the row an older build stored when no model was available.

    The bytes are produced by the current owner (``_store_explainer``) so the
    projection under test is the shipped one; only ``provenance`` is the legacy
    fact this ticket is about.
    """
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )
    view, _status = explainer._store_explainer(
        binding=binding,
        complexity=explainer.COMPLEXITY_STATIC,
        title=UNIT_TITLE,
        summary_markdown=f"## {UNIT_TITLE}\n\n旧版占位讲解。",
        html="",
        fallback_blocks=[
            {"id": "el_summary", "component": "markdown", "props": {"text": "旧版占位讲解。"}}
        ],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
        provenance=explainer.PROVENANCE_FALLBACK,
        db_path=db_path,
    )
    return view


def _api_client(db_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The real ``app.api.router`` on this temp DB, with the app's own handlers."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router
    from app.main import model_unavailable_handler
    from app.storage import database as storage_database

    monkeypatch.setattr(
        storage_database, "get_default_data_dir", lambda: db_path.parent.parent
    )
    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: db_path)
    app = FastAPI()
    app.include_router(api_router)
    app.add_exception_handler(model_access.ModelUnavailable, model_unavailable_handler)
    return TestClient(app)


# ---------------------------------------------------------------------------
# Generation + cache semantics
# ---------------------------------------------------------------------------


def test_first_generation_calls_model_and_persists_interactive(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["complexity"] == "interactive"
    assert result["provenance"] == "model"
    assert len(model.calls) == 1

    view = result["artifact"]
    assert view["kind"] == "interactive_html"
    assert view["rendererKind"] == "interactive_html"
    assert view["revision"] == 1
    document = view["document"]
    assert set(document) >= {
        "title",
        "kind",
        "complexity",
        "summaryMarkdown",
        "html",
        "fallbackBlocks",
        "stateSnapshotTemplate",
        "provenance",
    }
    assert document["title"] == INTERACTIVE_RESPONSE["title"]
    assert document["kind"] == "interactive_html"
    assert document["complexity"] == "interactive"
    assert "二分查找的边界" in document["summaryMarkdown"]
    assert "[原文 p.3]" in document["summaryMarkdown"]
    explainer.validate_interactive_html(document["html"])


def test_repeated_request_is_a_cache_hit_without_model_call(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])
    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    second = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert second["status"] == "cache_hit"
    assert second["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert len(model.calls) == 1


def test_force_interactive_upgrades_a_static_cache(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [STATIC_RESPONSE, STATIC_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert first["status"] == "generated"
    assert first["complexity"] == "static_card"

    forced = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert forced["status"] == "regenerated"
    assert forced["complexity"] == "interactive"
    assert forced["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert forced["artifact"]["revision"] == 2
    assert len(model.calls) == 2

    replay = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert replay["status"] == "cache_hit"
    assert replay["complexity"] == "interactive"
    assert len(model.calls) == 2


def test_interactive_regenerate_to_static_keeps_one_record_for_get(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """interactive → regenerate(static) → GET must read the single record."""
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE, STATIC_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = first["artifact"]["artifactId"]
    assert first["complexity"] == "interactive"

    downgraded = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )
    assert downgraded["status"] == "regenerated"
    assert downgraded["complexity"] == "static_card"
    assert downgraded["artifact"]["artifactId"] == artifact_id

    read_back = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert read_back["status"] == "cache_hit"
    assert read_back["artifact"]["artifactId"] == artifact_id
    assert read_back["artifact"]["document"]["complexity"] == "static_card"
    historical = artifact_service.get_artifact(artifact_id, revision=1, db_path=db_path)
    assert historical["document"]["complexity"] == "interactive"
    assert len(model.calls) == 2


def test_static_to_force_upgrade_is_the_same_record(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [STATIC_RESPONSE, STATIC_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = first["artifact"]["artifactId"]
    assert first["complexity"] == "static_card"

    forced = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert forced["artifact"]["artifactId"] == artifact_id
    assert forced["complexity"] == "interactive"

    read_back = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert read_back["artifact"]["artifactId"] == artifact_id
    assert read_back["artifact"]["document"]["complexity"] == "interactive"


def test_regenerate_preserves_the_previous_artifact_revision(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE, STATIC_RESPONSE])

    created = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = created["artifact"]["artifactId"]
    first = artifact_service.get_artifact(artifact_id, db_path=db_path)

    regenerated = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )

    assert regenerated["status"] == "regenerated"
    assert regenerated["artifact"]["artifactId"] == artifact_id
    assert regenerated["artifact"]["revision"] == first["revision"] + 1
    assert len(model.calls) == 2

    old = artifact_service.get_artifact(artifact_id, revision=first["revision"], db_path=db_path)
    assert old == first
    assert artifact_service.get_artifact(artifact_id, db_path=db_path)["document"]["complexity"] == "static_card"
    with pytest.raises(artifact_service.ArtifactError) as unavailable:
        artifact_service.get_artifact(artifact_id, revision=3, db_path=db_path)
    assert unavailable.value.code == "RESOURCE_NOT_FOUND"


def test_model_failure_with_existing_cache_keeps_old_row(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])
    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    artifact_id = first["artifact"]["artifactId"]
    before = first["artifact"]["document"]["summaryMarkdown"]

    def _raise(*args, **kwargs):  # pragma: no cover - refusal path
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _raise)

    with pytest.raises(model_access.ModelUnavailable):
        explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
        )

    read_back = artifact_service.get_artifact(artifact_id, db_path=db_path)
    assert read_back["document"]["summaryMarkdown"] == before


def test_no_model_with_no_cache_reports_the_setup_step_and_writes_nothing(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#391: the first generation without a model is an error, not an artifact."""
    _refuse_model(monkeypatch)
    before = _explainer_row_count(db_path)

    with pytest.raises(model_access.ModelUnavailable) as refused:
        explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, db_path=db_path
        )

    assert refused.value.code == "MODEL_NOT_CONFIGURED"
    assert refused.value.settings_path == model_access.SETTINGS_PATH
    assert "提供商" in refused.value.message
    assert _explainer_row_count(db_path) == before, "no stand-in artifact may be written"
    with pytest.raises(explainer.ExplainerError) as read:
        explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert read.value.code == "RESOURCE_NOT_FOUND"


def test_provider_failure_with_no_cache_writes_no_artifact(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.llm_client import LLMRequestError

    class FailingModel:
        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            raise LLMRequestError("connection reset")

    monkeypatch.setattr(
        model_access, "require_client", lambda **_kwargs: (FailingModel(), "fake")
    )
    before = _explainer_row_count(db_path)

    with pytest.raises(explainer.ExplainerError) as failed:
        explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, db_path=db_path
        )

    assert failed.value.code == "PROVIDER_UNAVAILABLE"
    assert failed.value.status == 502
    assert _explainer_row_count(db_path) == before


def test_legacy_fallback_row_stays_readable_with_its_real_provenance(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older ``deterministic_fallback`` row opens offline, marked as it is."""
    legacy = _store_legacy_fallback_row(db_path)
    _refuse_model(monkeypatch)  # the read path must never need a model

    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)

    assert cached["status"] == "cache_hit"
    assert cached["provenance"] == explainer.PROVENANCE_FALLBACK
    assert cached["artifact"]["document"]["provenance"] == explainer.PROVENANCE_FALLBACK
    assert cached["artifact"]["artifactId"] == legacy["artifactId"]
    assert cached["artifact"]["revision"] == legacy["revision"]
    assert _explainer_row_count(db_path) == 1, "reading must not write a second row"


def test_legacy_fallback_row_is_not_a_formal_cache_hit(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured model replaces the legacy stand-in on a normal request."""
    legacy = _store_legacy_fallback_row(db_path)
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert len(model.calls) == 1, "a legacy fallback is not a 0-token hit"
    assert result["status"] == "regenerated"
    assert result["provenance"] == explainer.PROVENANCE_MODEL
    assert result["artifact"]["document"]["complexity"] == "interactive"
    # The old version is kept as its own revision, with its real provenance.
    old = artifact_service.get_artifact(
        legacy["artifactId"], revision=legacy["revision"], db_path=db_path
    )
    assert old["document"]["provenance"] == explainer.PROVENANCE_FALLBACK
    assert result["artifact"]["revision"] == legacy["revision"] + 1

    replay = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert replay["status"] == "cache_hit"
    assert len(model.calls) == 1, "the real generation is now a 0-token hit"


def test_api_router_reports_model_not_configured_without_writing(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wire answer for a first generation without a model: 503 + entry."""
    _refuse_model(monkeypatch)
    client = _api_client(db_path, monkeypatch)

    created = client.post("/api/artifacts/explainers", json={"learningUnitId": UNIT_ID})

    assert created.status_code == 503, created.text
    detail = created.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["settingsPath"] == model_access.SETTINGS_PATH
    assert detail["reason"] == "no_profile"
    assert _explainer_row_count(db_path) == 0

    read = client.get("/api/artifacts/explainers", params={"learningUnitId": UNIT_ID})
    assert read.status_code == 404, read.text
    assert read.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_get_unit_explanation_is_read_only(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])
    explainer.get_or_generate_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    before = checkpointed_bytes(db_path)

    cached = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)

    assert len(model.calls) == 1, "the GET path must not call the model"
    assert cached["status"] == "cache_hit"
    assert cached["artifact"]["artifactId"]
    assert cached["artifact"]["document"]["complexity"] == "interactive"
    assert checkpointed_bytes(db_path) == before


def test_get_envelope_fills_a_legacy_record_without_writing(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older cached row (no title/kind, OpenUI v2 blocks) still opens."""
    _refuse_model(monkeypatch)  # any model call would raise, proving 0 requests
    artifact_id = explainer._cache_artifact_id(
        {"id": UNIT_ID, "content_revision_id": "rev1"}
    )
    legacy_document = {
        "complexity": "static_card",
        "summaryMarkdown": "## 旧版讲解\n\n旧版摘要 [原文 p.3]。",
        "html": "",
        "fallbackBlocks": [
            {"id": "el_summary", "component": "markdown", "props": {"text": "旧版摘要"}},
            {
                "id": "el_steps",
                "component": "steps",
                "props": {"title": "要点", "steps": ["一", "二"]},
            },
        ],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "provenance": "model",
    }
    artifact_service.create_artifact(
        kind="interactive_html",
        title="老记录讲解",
        document=legacy_document,
        raw=legacy_document["summaryMarkdown"],
        sources=[],
        catalog_version=explainer.EXPLAINER_CATALOG_VERSION,
        schema_version=explainer.EXPLAINER_SCHEMA_VERSION,
        artifact_id=artifact_id,
        db_path=db_path,
    )
    before = checkpointed_bytes(db_path)

    envelope = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)

    assert checkpointed_bytes(db_path) == before, "the GET DTO must not write"
    assert set(envelope) == {
        "status",
        "complexity",
        "provenance",
        "materialScope",
        "demoShape",
        "demoFamily",
        "demoFallbackReason",
        "artifact",
    }
    # A row written before the marker existed was always material-grounded.
    assert envelope["materialScope"] == "material"
    assert envelope["status"] == "cache_hit"
    assert envelope["complexity"] == "static_card"
    assert envelope["provenance"] == "model"
    # A row written before #435 is the paging panel, and it says so instead of
    # claiming a mechanism diagram it does not have.
    assert envelope["demoShape"] == "steps"
    assert envelope["demoFallbackReason"] is None
    document = envelope["artifact"]["document"]
    assert document["title"] == "老记录讲解"
    assert document["kind"] == "interactive_html"
    assert document["summaryMarkdown"] == legacy_document["summaryMarkdown"]
    blocks = document["fallbackBlocks"]
    assert [block["kind"] for block in blocks] == ["markdown", "steps"]
    assert [block["text"] for block in blocks] == ["旧版摘要", "一\n二"]
    assert blocks[1]["steps"] == ["一", "二"]
    # Additive only: the stored OpenUI v2 fields survive in the DTO...
    assert blocks[0]["component"] == "markdown"
    assert blocks[0]["props"]["text"] == "旧版摘要"

    # ...and the row itself is still stored exactly as before (no title/kind).
    stored = artifact_service.get_artifact(artifact_id, db_path=db_path)["document"]
    assert "title" not in stored and "kind" not in stored
    assert stored["fallbackBlocks"] == legacy_document["fallbackBlocks"]


def test_get_unit_explanation_missing_is_frozen_not_found(db_path: Path) -> None:
    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)

    assert excinfo.value.code == "RESOURCE_NOT_FOUND"
    assert excinfo.value.status == 404


def test_real_api_router_serves_explainer_post_and_get(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Smoke the real ``app.api.router`` (temp DB, mock model, no startup)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router
    from app.storage import database as storage_database

    monkeypatch.setattr(storage_database, "get_default_data_dir", lambda: db_path.parent.parent)
    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: db_path)
    _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])

    app = FastAPI()
    app.include_router(api_router)
    client = TestClient(app)

    created = client.post("/api/artifacts/explainers", json={"learningUnitId": UNIT_ID})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "generated"
    assert body["artifact"]["rendererKind"] == "interactive_html"

    read = client.get(
        "/api/artifacts/explainers", params={"learningUnitId": UNIT_ID}
    )
    assert read.status_code == 200, read.text
    read_body = read.json()
    assert set(read_body) == {
        "status",
        "complexity",
        "provenance",
        "materialScope",
        "demoShape",
        "demoFamily",
        "demoFallbackReason",
        "artifact",
    }
    assert read_body["materialScope"] == "material"
    assert read_body["artifact"]["artifactId"] == body["artifact"]["artifactId"]
    assert read_body["artifact"]["document"]["title"]
    assert read_body["artifact"]["document"]["kind"] == "interactive_html"

    replay = client.post("/api/artifacts/explainers", json={"learningUnitId": UNIT_ID})
    assert replay.status_code == 200
    assert replay.json()["status"] == "cache_hit"

    both = client.post(
        "/api/artifacts/explainers",
        json={"learningUnitId": UNIT_ID, "studyThreadId": "thread-1"},
    )
    assert both.status_code == 422

    missing = client.get(
        "/api/artifacts/explainers", params={"learningUnitId": "missing-unit"}
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


# ---------------------------------------------------------------------------
# Static validation: defence logic only
# ---------------------------------------------------------------------------


def test_concurrent_first_requests_share_one_model_call_and_one_row(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two simultaneous first POSTs must not double-call the model or 500."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])
    barrier = threading.Barrier(2)

    def worker() -> dict:
        barrier.wait()
        return explainer.get_or_generate_unit_explanation(
            learning_unit_id=UNIT_ID, db_path=db_path
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker), pool.submit(worker)]
        results = [future.result() for future in futures]

    assert len(model.calls) == 1
    assert {result["artifact"]["artifactId"] for result in results} == {
        results[0]["artifact"]["artifactId"]
    }
    assert {result["status"] for result in results} <= {"generated", "cache_hit"}
    with database.readonly_connection(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE renderer_kind = 'interactive_html'"
        ).fetchone()[0]
    assert count == 1


def test_store_explainer_recovers_from_a_cross_process_unique_race(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A losing INSERT re-reads the winner instead of surfacing a 500."""
    import sqlite3

    _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])
    original = artifact_service.create_artifact

    def racing_create(**kwargs):
        original(**kwargs)  # simulate the other process winning the same id
        raise sqlite3.IntegrityError("UNIQUE constraint failed: artifacts.id")

    monkeypatch.setattr(artifact_service, "create_artifact", racing_create)

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "cache_hit"
    assert result["artifact"]["artifactId"]
    with database.readonly_connection(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE renderer_kind = 'interactive_html'"
        ).fetchone()[0]
    assert count == 1


def _legacy_interactive_html() -> str:
    """A 0f4a22e4 cached iframe: same template, old frozen script bytes."""
    html = _trusted_html()
    assert explainer._EXECUTABLE_SCRIPT in html
    return html.replace(explainer._EXECUTABLE_SCRIPT, OLD_EXECUTABLE_SCRIPT)


def test_get_projects_a_known_legacy_script_without_writing(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 0f4a22e4 cache gets the new snapshot channel with 0 model/0 writes."""
    assert hashlib.sha256(OLD_EXECUTABLE_SCRIPT.encode()).hexdigest() == (
        OLD_EXECUTABLE_SCRIPT_SHA256
    )
    _refuse_model(monkeypatch)  # any model call would raise, proving 0 requests
    artifact_id = explainer._cache_artifact_id(
        {"id": UNIT_ID, "content_revision_id": "rev1"}
    )
    legacy_html = _legacy_interactive_html()
    legacy_document = {
        "complexity": "interactive",
        "summaryMarkdown": "## 旧版交互讲解\n\n带步骤的旧缓存 [原文 p.3]。",
        "html": legacy_html,
        "fallbackBlocks": [
            {"id": "el_summary", "component": "markdown", "props": {"text": "旧版摘要"}},
        ],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "provenance": "model",
    }
    artifact_service.create_artifact(
        kind="interactive_html",
        title="旧版交互讲解",
        document=legacy_document,
        raw=legacy_document["summaryMarkdown"],
        sources=[],
        catalog_version=explainer.EXPLAINER_CATALOG_VERSION,
        schema_version=explainer.EXPLAINER_SCHEMA_VERSION,
        artifact_id=artifact_id,
        db_path=db_path,
    )
    before = checkpointed_bytes(db_path)

    envelope = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)

    assert checkpointed_bytes(db_path) == before, "projection must not write the row"
    projected = envelope["artifact"]["document"]["html"]
    assert projected != legacy_html
    assert explainer._EXECUTABLE_SCRIPT in projected
    assert OLD_EXECUTABLE_SCRIPT not in projected
    assert explainer.PARENT_SNAPSHOT_MESSAGE_TYPE in projected
    explainer.validate_interactive_html(projected)

    stored = artifact_service.get_artifact(artifact_id, db_path=db_path)["document"]
    assert stored["html"] == legacy_html


def test_generic_artifact_get_projects_a_known_legacy_script(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _refuse_model(monkeypatch)
    artifact_id = explainer._cache_artifact_id(
        {"id": UNIT_ID, "content_revision_id": "rev1"}
    )
    legacy_html = _legacy_interactive_html()
    legacy_document = {
        "complexity": "interactive",
        "summaryMarkdown": "## 旧版交互讲解\n\n带步骤的旧缓存。",
        "html": legacy_html,
        "fallbackBlocks": [
            {"id": "el_summary", "component": "markdown", "props": {"text": "旧版摘要"}},
            {
                "id": "el_steps",
                "component": "steps",
                "props": {
                    "title": "要点",
                    "steps": [
                        {"label": "一", "text": "第一步。", "page": None},
                        {"label": "二", "text": "第二步。", "page": None},
                    ],
                },
            },
        ],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "provenance": "model",
    }
    artifact_service.create_artifact(
        kind="interactive_html",
        title="旧版交互讲解",
        document=legacy_document,
        raw=legacy_document["summaryMarkdown"],
        sources=[],
        catalog_version=explainer.EXPLAINER_CATALOG_VERSION,
        schema_version=explainer.EXPLAINER_SCHEMA_VERSION,
        artifact_id=artifact_id,
        db_path=db_path,
    )
    client = _api_client(db_path, monkeypatch)

    response = client.get(f"/api/artifacts/{artifact_id}")

    assert response.status_code == 200, response.text
    document = response.json()["document"]
    assert document["html"] != legacy_html
    assert explainer._EXECUTABLE_SCRIPT in document["html"]
    assert OLD_EXECUTABLE_SCRIPT not in document["html"]
    explainer.validate_interactive_html(document["html"])
    assert [(block["kind"], block["text"]) for block in document["fallbackBlocks"]] == [
        ("markdown", "旧版摘要"),
        ("steps", "第一步。\n第二步。"),
    ]
    stored = artifact_service.get_artifact(artifact_id, db_path=db_path)["document"]
    assert stored["html"] == legacy_html
    assert "kind" not in stored["fallbackBlocks"][0]


def test_untrusted_existing_row_is_not_kept_as_usable(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact_id = explainer._cache_artifact_id(
        {"id": UNIT_ID, "content_revision_id": "rev1"}
    )
    untrusted_html = _trusted_html().replace(
        explainer._EXECUTABLE_SCRIPT,
        "(function(){window.parent.postMessage({type:'zhifan:explainer-snapshot'},'*');})();",
    )
    artifact_service.create_artifact(
        kind="interactive_html",
        title="不可信旧讲解",
        document={
            "complexity": "interactive",
            "materialScope": "material",
            "summaryMarkdown": "## 旧摘要\n\n旧内容。",
            "html": untrusted_html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
            "provenance": "model",
        },
        raw="旧内容",
        sources=[],
        catalog_version=explainer.EXPLAINER_CATALOG_VERSION,
        schema_version=explainer.EXPLAINER_SCHEMA_VERSION,
        artifact_id=artifact_id,
        db_path=db_path,
    )
    degraded = _mechanism_response(demo=_mutated_demo(_one_participant))
    model = _stub_model(monkeypatch, [degraded])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, regenerate=True, db_path=db_path
    )

    assert len(model.calls) == 1
    assert result["status"] == "regenerated"
    assert result["artifact"]["revision"] == 2
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"].startswith("mechanism:")
    document = result["artifact"]["document"]
    assert document["summaryMarkdown"] == degraded["summaryMarkdown"]
    assert explainer._EXECUTABLE_SCRIPT in document["html"]
    explainer.validate_interactive_html(document["html"])


def test_unknown_interactive_html_degrades_to_static() -> None:
    """An unverifiable script is never served; the summary stays readable."""
    unknown_html = _trusted_html().replace(
        explainer._EXECUTABLE_SCRIPT,
        "(function(){window.parent.postMessage({type:'zhifan:explainer-snapshot'},'*');})();",
    )
    document = explainer._wire_document(
        {
            "title": "未知脚本",
            "document": {
                "complexity": "interactive",
                "summaryMarkdown": "## 未知脚本\n\n静态摘要。",
                "html": unknown_html,
                "fallbackBlocks": [],
                "provenance": "model",
            },
        }
    )
    assert document["html"] == ""
    assert document["summaryMarkdown"] == "## 未知脚本\n\n静态摘要。"


def test_untrusted_html_downgrades_the_dto_complexity_and_demo_fields() -> None:
    """被拒的脚本不能只清空 html，却仍在 DTO 里声称可操作的解释演示。"""
    unknown_html = _trusted_html().replace(
        explainer._EXECUTABLE_SCRIPT,
        "(function(){window.parent.postMessage({type:'zhifan:explainer-snapshot'},'*');})();",
    )
    document = explainer._wire_document(
        {
            "title": "未知脚本",
            "document": {
                "complexity": "interactive",
                "summaryMarkdown": "## 未知脚本\n\n静态摘要。",
                "html": unknown_html,
                "fallbackBlocks": [],
                "demoShape": "param",
                "demoFamily": "quadratic",
                "provenance": "model",
            },
        }
    )

    assert document["html"] == ""
    assert document["complexity"] == "static_card"
    assert document["demoShape"] == "steps"
    assert document["demoFamily"] is None
    assert document["demoFallbackReason"] == "html:untrusted"
    assert document["summaryMarkdown"] == "## 未知脚本\n\n静态摘要。"


@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(
            lambda html: html.replace(
                'http-equiv="Content-Security-Policy"',
                'http-equiv="Content-Security-Policy-broken"',
                1,
            ),
            id="meta",
        ),
        pytest.param(
            lambda html: html.replace(
                'id="explainer-data">', 'id="explainer-data">broken', 1
            ),
            id="data",
        ),
        pytest.param(
            lambda html: html.replace("<style>", "<style>body{color:red}", 1),
            id="style",
        ),
    ],
)
def test_known_script_with_broken_document_structure_is_degraded(corrupt) -> None:
    trusted = _trusted_html()
    broken = corrupt(trusted)
    assert broken != trusted
    view = {
        "title": "损坏的讲解",
        "document": {
            "complexity": "interactive",
            "summaryMarkdown": "仍可读的摘要。",
            "html": broken,
            "fallbackBlocks": [],
            "provenance": "model",
        },
    }
    assert explainer.is_usable_interactive(
        {
            "document": {
                "complexity": "interactive",
                "html": trusted,
                "fallbackBlocks": [],
                "provenance": "model",
            }
        }
    )
    assert not explainer.is_usable_interactive(view)

    document = explainer._wire_document(view)

    assert document["html"] == ""
    assert document["complexity"] == "static_card"
    assert document["demoFallbackReason"] == "html:untrusted"
    assert document["summaryMarkdown"] == "仍可读的摘要。"


def _trusted_html() -> str:
    return explainer._render_interactive_html(
        title="二分查找",
        summary="取中点比较",
        steps=[
            {"label": "取中点", "text": "计算中点。", "page": 3},
            {"label": "缩小", "text": "区间减半。", "page": 3},
        ],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
    )


def test_validate_interactive_html_accepts_the_trusted_template() -> None:
    explainer.validate_interactive_html(_trusted_html())


def test_frozen_script_replies_to_parent_snapshot_requests_with_request_id() -> None:
    """The parent (#884) asks with request-snapshot; the script replies with a real
    snapshot and echoes its requestId. No unsolicited reply: only valid parent
    requests get an answer."""
    explainer.validate_interactive_html(_trusted_html())
    script = explainer._EXECUTABLE_SCRIPT
    assert explainer.PARENT_SNAPSHOT_MESSAGE_TYPE in script
    assert "zhifan:explainer:request-snapshot" in script
    assert 'addEventListener("message"' in script
    assert "event.source !== window.parent" in script
    assert "if (values) { emitSnapshot(values, message.requestId); }" in script


_DEMO_RUNTIME_HARNESS = """
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const elements = {};
function makeElement(id) {
  let tagName = "DIV";
  if (id === "step") { tagName = "INPUT"; }
  else if (id.indexOf("step-") === 0) { tagName = "BUTTON"; }
  return {
    id: id, tagName: tagName, textContent: "", disabled: false,
    value: payload.values[id] || "", attributes: {}, listeners: {},
    setAttribute(key, value) { this.attributes[key] = String(value); },
    removeAttribute(key) { delete this.attributes[key]; },
    addEventListener(type, handler) {
      (this.listeners[type] = this.listeners[type] || []).push(handler);
    },
    trigger(type) {
      for (const handler of this.listeners[type] || []) {
        handler.call(this, { target: this });
      }
    }
  };
}
for (const id of payload.ids) { elements[id] = makeElement(id); }
elements["explainer-data"].textContent = payload.dataText;
const messages = [];
const windowListeners = {};
const window = {
  parent: { postMessage(message, origin) { messages.push({ message, origin }); } },
  addEventListener(type, handler) {
    (windowListeners[type] = windowListeners[type] || []).push(handler);
  }
};
const document = {
  getElementById(id) {
    if (!Object.prototype.hasOwnProperty.call(elements, id)) {
      throw new Error("missing element " + id);
    }
    return elements[id];
  },
  body: { scrollHeight: 480 }
};
const context = {
  document, window, console, JSON, Math, Object, Number, String, Array,
  isFinite, Boolean
};
vm.createContext(context);
vm.runInContext(payload.script, context);
for (const item of payload.inbound) {
  const event = {
    data: item.data,
    source: item.source === "other" ? { postMessage() {} } : window.parent
  };
  for (const handler of windowListeners["message"] || []) {
    handler.call(window, event);
  }
}
elements["snapshot"].trigger("click");
console.log(JSON.stringify({ messages }));
"""


def _run_demo_runtime(html: str, inbound: list[dict]) -> list[dict]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen explainer runtime")
    data_match = re.search(
        r'<script type="application/json" id="explainer-data">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert data_match is not None
    values: dict[str, str] = {}
    for tag in re.findall(r"<input\b[^>]*>", html, re.DOTALL):
        id_match = re.search(r'id="([^"]+)"', tag)
        value_match = re.search(r'value="([^"]+)"', tag)
        if id_match and value_match:
            values[id_match.group(1)] = value_match.group(1)
    payload = {
        "ids": sorted(set(re.findall(r'id="([^"]+)"', html))),
        "values": values,
        "dataText": data_match.group(1),
        "script": explainer._EXECUTABLE_SCRIPT,
        "inbound": inbound,
    }
    result = subprocess.run(
        [node, "-e", _DEMO_RUNTIME_HARNESS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["messages"]


def test_demo_steps_runtime_replies_to_snapshot_requests_and_keeps_click_emit() -> None:
    messages = _run_demo_runtime(
        _trusted_html(),
        [
            {"data": {"type": "zhifan:explainer:request-snapshot", "requestId": "req-1"}},
            {"data": {"type": "zhifan:explainer:request-snapshot", "requestId": ""}},
            {
                "data": {
                    "type": "zhifan:explainer:request-snapshot",
                    "requestId": "req-other",
                },
                "source": "other",
            },
            {"data": {"type": "zhifan:explainer:request-snapshot", "requestId": 5}},
            {"data": {"type": "zhifan:other", "requestId": "req-x"}},
        ],
    )
    replies = [
        entry["message"]
        for entry in messages
        if entry["message"].get("requestId") is not None
    ]
    assert [entry["requestId"] for entry in replies] == ["req-1"]
    assert replies[0]["type"] == "zhifan:explainer:snapshot"
    assert "取中点" in replies[0]["summary"]
    assert replies[0]["snapshot"]["markdown"] == replies[0]["summary"]
    types = [entry["message"]["type"] for entry in messages]
    assert types.count("zhifan:explainer-snapshot") == 1
    assert types.count("zhifan:explainer:snapshot") == 2
    assert types.count("zhifan:explainer-height") >= 1


def test_validate_interactive_html_rejects_external_resources() -> None:
    cases = [
        "<img src=\"https://evil.example/x.png\">",
        "<link rel=\"stylesheet\" href=\"https://evil.example/x.css\">",
        "<iframe src=\"https://evil.example\"></iframe>",
        "<form action=\"https://evil.example/submit\"></form>",
        "<a href=\"https://evil.example\">x</a>",
        "<script src=\"https://evil.example/x.js\"></script>",
        "<object data=\"https://evil.example\"></object>",
        "<embed src=\"https://evil.example\"></embed>",
    ]
    for payload in cases:
        html = _trusted_html().replace("</body>", payload + "</body>")
        with pytest.raises(ValueError):
            explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_a_non_frozen_script() -> None:
    html = _trusted_html()
    tampered = html.replace(explainer._EXECUTABLE_SCRIPT, "window.top.postMessage('x', '*');")
    with pytest.raises(ValueError, match="固定可信脚本"):
        explainer.validate_interactive_html(tampered)


def test_validate_interactive_html_rejects_unsafe_css() -> None:
    for payload in (
        "@import url(https://evil.example/x.css);",
        "background: url(https://evil.example/x.png);",
    ):
        html = _trusted_html().replace(
            "--v2-bg:#f6f4ef;", f"{payload}--v2-bg:#f6f4ef;"
        )
        with pytest.raises(ValueError, match="固定可信样式"):
            explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_any_non_template_style() -> None:
    """The style block is byte-frozen, not merely keyword-filtered."""
    html = _trusted_html().replace(
        "button:hover{border-color:var(--v2-accent);color:var(--v2-accent)}",
        "button:hover{border-color:var(--v2-accent);color:var(--v2-accent)}"
        "body{background:red}",
    )
    with pytest.raises(ValueError, match="固定可信样式"):
        explainer.validate_interactive_html(html)


def test_generated_html_carries_a_deny_by_default_csp() -> None:
    html = _trusted_html()
    assert 'http-equiv="Content-Security-Policy"' in html
    assert "default-src 'none'" in html
    assert "connect-src 'none'" in html
    assert "img-src 'none'" in html
    explainer.validate_interactive_html(html)


def test_the_pinned_inline_hashes_still_describe_the_current_template_bytes() -> None:
    """钉住的哈希必须等于当前模板字节：否则真机 iframe 空白。

    iframe 的 HTML 是后端**运行时**给的，不在前端打包产物里，任何宿主都推算不出
    它的 ``'sha256-…'``。这两个值原本由人写进
    ``frontend/src-tauri/tauri.conf.json``（Tauri 的窗口 CSP），Tauri 退役后宿主级
    CSP 没有载体（MyGo 1.0.0-beta.6 不提供 CSP 配置，见 PR 记录的缺口），所以这里
    只把**当前冻结字节**钉住防漂移：``_EXECUTABLE_SCRIPT`` / ``_trusted_style()`` 一改，
    本测试立刻变红，逼着重算并重跑真机验证。本断言本身不证明字节经过审计。
    """
    import base64

    #: 当前字节的 pin。上一对曾在真机验收（``.logs/ux-v4-wire-20261119``）验证；
    #: #885 之后（含本修复轮）的字节只在此固定，真机/桌面复核仍为 NOT RUN。
    pinned = {
        "script": "lHnnq+x0A5VT9awt2uaooX6Ekib301ExmvwR+WkxUG4=",
        "style": "tpAdv8YMC1EQA34nt1RUaUL8wdyDssL4ZnbAuwgAy58=",
    }

    def b64(text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return base64.b64encode(digest).decode()

    assert b64(explainer._EXECUTABLE_SCRIPT) == pinned["script"]
    assert b64(explainer._trusted_style()) == pinned["style"]


def test_validate_interactive_html_requires_the_trusted_csp_meta() -> None:
    """A missing CSP meta is refused (the style/script freeze alone is not enough)."""
    html = _trusted_html().replace(
        f'<meta http-equiv="Content-Security-Policy" content="{explainer._CONTENT_SECURITY_POLICY}">\n',
        "",
    )
    with pytest.raises(ValueError, match="缺少 Content-Security-Policy meta"):
        explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_a_weakened_csp_meta() -> None:
    html = _trusted_html().replace(
        f'content="{explainer._CONTENT_SECURITY_POLICY}"',
        'content="default-src *"',
    )
    with pytest.raises(ValueError, match="与可信策略不一致"):
        explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_duplicate_csp_metas() -> None:
    csp_meta = (
        f'<meta http-equiv="Content-Security-Policy" '
        f'content="{explainer._CONTENT_SECURITY_POLICY}">'
    )
    html = _trusted_html().replace(csp_meta, csp_meta + csp_meta, 1)
    with pytest.raises(ValueError, match="只能出现一次"):
        explainer.validate_interactive_html(html)


def test_validate_interactive_html_requires_csp_before_style_and_scripts() -> None:
    csp_meta = (
        f'<meta http-equiv="Content-Security-Policy" '
        f'content="{explainer._CONTENT_SECURITY_POLICY}">\n'
    )
    html = _trusted_html().replace(csp_meta, "", 1).replace(
        "</head>", csp_meta + "</head>", 1
    )
    with pytest.raises(ValueError, match="必须位于 style/script 之前"):
        explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_duplicate_csp_attributes() -> None:
    csp_meta = (
        f'<meta http-equiv="Content-Security-Policy" '
        f'content="{explainer._CONTENT_SECURITY_POLICY}">'
    )
    duplicated = (
        f'<meta http-equiv="Content-Security-Policy" '
        f'http-equiv="Content-Security-Policy" '
        f'content="{explainer._CONTENT_SECURITY_POLICY}">'
    )
    html = _trusted_html().replace(csp_meta, duplicated, 1)
    with pytest.raises(ValueError, match="重复属性"):
        explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_non_csp_http_equiv() -> None:
    html = _trusted_html().replace(
        "</head>",
        '<meta http-equiv="refresh" content="0;url=https://evil.example"></head>',
        1,
    )
    with pytest.raises(ValueError, match="http-equiv 只允许"):
        explainer.validate_interactive_html(html)


def test_validate_interactive_html_rejects_non_json_data_node() -> None:
    html = _trusted_html()
    tampered = html.replace(
        "explainer-data\">",
        "explainer-data\">not-json",
        1,
    )
    with pytest.raises(ValueError, match="合法 JSON"):
        explainer.validate_interactive_html(tampered)


# ---------------------------------------------------------------------------
# No-material mode (issue #172-A / DEF-03 / PRD P0-01)
#
# A thread does not have to be bound to a learning unit. Without one the
# explainer is a *normal* branch: general knowledge, no source refs, no page
# anchors, and an explicit ``materialScope: "none"`` marker. The material branch
# must stay byte-for-byte the same behaviour.
# ---------------------------------------------------------------------------

THREAD_ID = "thread-no-material"
#: The conversation the thread belongs to. Its id is what the DSH run path pins
#: on the wire, so a direct call in the same conversation must send the same id
#: (#520) instead of a second gateway session.
THREAD_CONVERSATION_ID = "conversation-subnet-1"
DRAFT_NOTE_ID = "note-draft-1"
DRAFT_BODY = "我的草稿：子网掩码是怎么把 IP 分成网络号和主机号的？"

NO_MATERIAL_RESPONSE = {
    "title": "子网掩码在做什么",
    "summaryMarkdown": "## 子网掩码在做什么\n\n这不是来自你的资料：掩码把 IP 分成网络号与主机号。",
    "complexity": "static_card",
    "steps": [
        {"label": "网络号", "text": "掩码为 1 的位属于网络号。", "page": None},
        {"label": "主机号", "text": "掩码为 0 的位属于主机号。", "page": None},
    ],
}


def _insert_thread(
    path: Path,
    *,
    thread_id: str = THREAD_ID,
    source: dict | None = None,
    note_id: str | None = None,
    title: str | None = "子网掩码怎么理解",
    problem_statement: str = "子网掩码到底在做什么？",
    conversation_id: str | None = None,
) -> None:
    with database.connection(path) as conn:
        if conversation_id is not None:
            conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at)"
                " VALUES (?, '', 't', 't')",
                (conversation_id,),
            )
        conn.execute(
            "INSERT INTO study_threads (id, title, problem_statement, checkpoint_summary,"
            " next_action, revision, source_json, note_id, conversation_id,"
            " review_session_id, deleted_at, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                thread_id,
                title,
                problem_statement,
                None,
                None,
                1,
                json.dumps(source, ensure_ascii=False) if source is not None else None,
                note_id,
                conversation_id,
                None,
                None,
                "t",
                "t",
            ),
        )


def _insert_draft_note(path: Path, *, note_id: str = DRAFT_NOTE_ID, body: str = DRAFT_BODY) -> None:
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO notes (id, current_revision, created_at, updated_at, deleted_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (note_id, 1, "t", "t", None),
        )
        conn.execute(
            "INSERT INTO note_revisions (note_id, revision, title, body_markdown,"
            " idempotency_key, request_fingerprint, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (note_id, 1, "子网掩码草稿", body, None, None, "t"),
        )


def test_unbound_thread_generates_a_no_material_explanation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No bound unit is a normal input: 200 + ``materialScope: "none"``."""
    _insert_thread(db_path)
    _insert_draft_note(db_path, note_id=DRAFT_NOTE_ID)
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET note_id = ? WHERE id = ?", (DRAFT_NOTE_ID, THREAD_ID)
        )
    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["materialScope"] == "none"
    document = result["artifact"]["document"]
    assert document["materialScope"] == "none"
    assert document["title"] == NO_MATERIAL_RESPONSE["title"]
    # No material → no chunk/document provenance to point at.
    assert result["artifact"]["sources"] == [
        {"kind": "study_thread", "id": THREAD_ID}
    ]
    # No fabricated page anchors and no page numbers on steps.
    assert "[原文 p." not in document["summaryMarkdown"]
    assert "[原文 p." not in json.dumps(document, ensure_ascii=False)
    assert "这不是来自你的资料" in document["summaryMarkdown"]
    # The model was told there is no material, and got the thread's own facts.
    question, context = model.calls[0]
    assert "没有绑定任何资料" in question
    assert "[原文 p.X]" in question  # explicit prohibition is in the prompt
    assert "没有绑定资料" in context
    assert "子网掩码到底在做什么" in context
    assert DRAFT_BODY in context
    assert "## 章节标题" not in context


def test_a_cited_passage_is_recorded_and_an_invented_one_is_not(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#519: the answer's own citation claims are verified, never echoed.

    ``chunk-1`` is the chunk this chapter was built from, so the quote that
    locates it - and that the answer shows - becomes a stored source with its
    page and chunk id. The second claim names no chunk of the material, so it
    disappears: the same list, one verified passage longer.
    """
    _stub_model(monkeypatch, [CITED_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["artifact"]["sources"] == [
        {
            "kind": "learning_unit",
            "id": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": "rev1",
        },
        {
            "kind": "chunk",
            "chunkId": "chunk-1",
            "documentId": DOC_ID,
            "contentRevisionId": "rev1",
            "learningUnitId": UNIT_ID,
            "page": 3,
            "excerpt": "比较中点后缩小到左半或右半",
        },
    ]


def test_a_quote_the_explanation_never_shows_is_not_recorded(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#519 review: a real passage the answer does not use is not its source.

    ``比较中点后缩小到左半或右半`` locates ``chunk-1`` at the current revision, so
    the material-side checks pass. The stored document shows neither the sentence
    nor anything else from it, so recording it would tell the reader "this came
    from here" about a claim the explanation never made.
    """
    _stub_model(monkeypatch, [UNCITED_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["artifact"]["sources"] == [
        {
            "kind": "learning_unit",
            "id": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": "rev1",
        }
    ]
    document = result["artifact"]["document"]
    assert "比较中点后缩小到左半或右半" not in document["summaryMarkdown"]


def test_material_mode_is_unchanged_and_still_cites_the_chunk(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bound thread keeps its chapter context, anchors and chunk provenance."""
    _insert_thread(
        db_path,
        source={"learningUnitId": UNIT_ID, "documentId": DOC_ID, "contentRevisionId": "rev1"},
    )
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert result["materialScope"] == "material"
    document = result["artifact"]["document"]
    assert document["materialScope"] == "material"
    assert "[原文 p.3]" in document["summaryMarkdown"]
    assert result["artifact"]["sources"] == [
        {"kind": "study_thread", "id": THREAD_ID},
        {
            "kind": "learning_unit",
            "id": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": "rev1",
        },
    ]
    question, context = model.calls[0]
    assert question == explainer._MODEL_PROMPT
    assert "## 章节标题" in context
    assert UNIT_TITLE in context
    assert "没有绑定资料" not in context


@pytest.mark.parametrize("bound", [False, True])
def test_workbench_cache_read_reports_model_setup_only_on_a_miss(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, bound: bool
) -> None:
    source = {"learningUnitId": UNIT_ID, "documentId": DOC_ID, "contentRevisionId": "rev1"}
    _insert_thread(db_path, source=source if bound else None)
    client = _api_client(db_path, monkeypatch)
    _refuse_model(monkeypatch)
    path = "/api/artifacts/explainers"
    params = {"studyThreadId": THREAD_ID}
    checked = {**params, "checkModel": "true"}
    before = checkpointed_bytes(db_path)

    missed = client.get(path, params=checked)
    assert missed.status_code == 503, missed.text
    assert missed.json()["detail"] == model_access.ModelUnavailable("no_profile").body()
    assert client.get(path, params=params).status_code == 404
    assert _explainer_row_count(db_path) == 0
    assert checkpointed_bytes(db_path) == before

    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE if bound else NO_MATERIAL_RESPONSE])
    available = client.get(path, params=checked)
    assert available.status_code == 404, available.text
    assert available.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert model.calls == []
    assert checkpointed_bytes(db_path) == before

    generated = client.post(path, json=params)
    assert generated.status_code == 200, generated.text
    _refuse_model(monkeypatch)
    before = checkpointed_bytes(db_path)
    cached = client.get(path, params=checked)
    assert cached.status_code == 200, cached.text
    assert cached.json()["artifact"]["artifactId"] == generated.json()["artifact"]["artifactId"]
    assert checkpointed_bytes(db_path) == before


def test_no_material_get_before_generation_is_404_not_422(db_path: Path) -> None:
    _insert_thread(db_path)

    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)

    assert excinfo.value.code == "RESOURCE_NOT_FOUND"
    assert excinfo.value.status == 404


def test_no_material_explanation_is_cached_per_thread_and_regenerable(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_thread(db_path)
    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE, NO_MATERIAL_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    replay = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert replay["status"] == "cache_hit"
    assert replay["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert replay["materialScope"] == "none"
    assert len(model.calls) == 1

    read_back = explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)
    assert read_back["status"] == "cache_hit"
    assert read_back["materialScope"] == "none"

    regenerated = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, regenerate=True, db_path=db_path
    )
    assert regenerated["status"] == "regenerated"
    assert regenerated["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert len(model.calls) == 2


def _recording_require_client(
    monkeypatch: pytest.MonkeyPatch, model: FakeModel
) -> list[str | None]:
    """Capture the upstream session each generation asks the client for.

    The explainer asks :func:`~app.services.model_access.client_for_attempt`, which
    is also where the transport shape is decided, so #520's conversation plumbing is
    recorded at that seam rather than a level below it.
    """
    seen: list[str | None] = []

    def _client_for_attempt(
        *, conversation_id: str | None = None, attempt_id: str | None = None
    ):
        del attempt_id
        seen.append(conversation_id)
        return model, "fake"

    monkeypatch.setattr(model_access, "client_for_attempt", _client_for_attempt)
    return seen


def test_a_thread_explainer_follows_the_thread_conversation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#520: a thread's generation belongs to that thread's conversation upstream.

    The DSH run path pins the same conversation id, so pinning it here shares one
    gateway session with the run instead of opening a second one beside it.
    """
    _insert_thread(db_path, conversation_id=THREAD_CONVERSATION_ID)
    seen = _recording_require_client(monkeypatch, FakeModel([NO_MATERIAL_RESPONSE]))

    explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert seen == [THREAD_CONVERSATION_ID]


def test_a_thread_without_a_conversation_keeps_the_process_wide_session(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No conversation id, nothing to follow: the process-wide id stands (#520)."""
    _insert_thread(db_path)
    seen = _recording_require_client(monkeypatch, FakeModel([NO_MATERIAL_RESPONSE]))

    explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert seen == [None]


def test_a_chapter_explainer_keeps_the_process_wide_session(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chapter explanation is cached per chapter and belongs to no dialogue."""
    seen = _recording_require_client(monkeypatch, FakeModel([INTERACTIVE_RESPONSE]))

    explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert seen == [None]


def test_a_chapter_bound_thread_explainer_follows_the_thread_conversation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#520: a bound thread's explainer follows that thread's conversation too.

    The bound branch reads the thread row to find its chapter; keeping that row on
    the binding is what lets the model call hand over the same conversation the
    no-material branch does, instead of the process-wide session. A chapter
    explanation that belongs to no thread keeps the process-wide id, which
    ``test_a_chapter_explainer_keeps_the_process_wide_session`` pins.
    """
    _insert_thread(
        db_path,
        conversation_id=THREAD_CONVERSATION_ID,
        source={
            "learningUnitId": UNIT_ID,
            "documentId": DOC_ID,
            "contentRevisionId": "rev1",
        },
    )
    seen = _recording_require_client(monkeypatch, FakeModel([INTERACTIVE_RESPONSE]))

    generated = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert generated["materialScope"] == "material"
    assert seen == [THREAD_CONVERSATION_ID]
    assert THREAD_CONVERSATION_ID != provider_headers.default_session_id()


def test_no_material_cache_misses_after_the_thread_revision_changes(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rewritten thread must not serve the explanation of its old statement.

    The no-material key is ``(thread id, thread revision)``, so the cache has to
    miss on a revision bump. Hitting here would mean the key silently dropped the
    revision again, and the learner would keep reading an explanation of a problem
    statement they replaced.
    """
    _insert_thread(db_path)
    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE, NO_MATERIAL_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert first["status"] == "generated"
    assert len(model.calls) == 1

    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET revision = revision + 1,"
            " problem_statement = ? WHERE id = ?",
            ("子网掩码和广播地址的关系是什么？", THREAD_ID),
        )

    after_rewrite = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert after_rewrite["status"] == "generated"
    assert after_rewrite["artifact"]["artifactId"] != first["artifact"]["artifactId"]
    assert len(model.calls) == 2


def test_no_material_drops_anchors_a_disobedient_model_invents(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_thread(db_path)
    _stub_model(
        monkeypatch,
        [
            {
                "title": "编造引用的讲解",
                "summaryMarkdown": "## 编造引用的讲解\n\n掩码把地址分段 [原文 p.9]。",
                "complexity": "static_card",
                "steps": [{"label": "一步", "text": "讲解。", "page": 9}],
            }
        ],
    )

    result = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    document = result["artifact"]["document"]
    assert "[原文 p." not in document["summaryMarkdown"]
    assert "掩码把地址分段" in document["summaryMarkdown"]
    assert result["materialScope"] == "none"


def test_no_material_without_a_model_is_an_honest_refusal(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No material + no model: report the setup step, never fake an explanation."""
    _insert_thread(db_path)
    _refuse_model(monkeypatch)
    before = _explainer_row_count(db_path)

    with pytest.raises(model_access.ModelUnavailable) as refused:
        explainer.get_or_generate_unit_explanation(
            study_thread_id=THREAD_ID, db_path=db_path
        )

    assert refused.value.code == "MODEL_NOT_CONFIGURED"
    assert refused.value.settings_path == model_access.SETTINGS_PATH
    assert _explainer_row_count(db_path) == before
    with pytest.raises(explainer.ExplainerError) as read:
        explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)
    assert read.value.code == "RESOURCE_NOT_FOUND"


def test_api_router_serves_a_no_material_thread_without_422(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router
    from app.storage import database as storage_database

    _insert_thread(db_path)
    monkeypatch.setattr(storage_database, "get_default_data_dir", lambda: db_path.parent.parent)
    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: db_path)
    _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE])

    app = FastAPI()
    app.include_router(api_router)
    client = TestClient(app)

    created = client.post("/api/artifacts/explainers", json={"studyThreadId": THREAD_ID})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["materialScope"] == "none"
    assert body["artifact"]["document"]["materialScope"] == "none"

    read = client.get("/api/artifacts/explainers", params={"studyThreadId": THREAD_ID})
    assert read.status_code == 200, read.text
    assert read.json()["materialScope"] == "none"


# ---------------------------------------------------------------------------
# Two demo shapes (#435): "steps" is the paging panel, "mechanism" is a real
# message / state diagram
#
# 用户的实际判断：学「三次握手怎么发生」的人拖滑杆，预期是过程在动，实际只是
# 换了一段话——滑杆翻页给出了错误的交互暗示。所以模型必须二选一：涉及时序 /
# 状态迁移 / 参数影响的用 mechanism（报文 + 参与者 + 状态），纯定义辨析用
# steps。模型仍然只给 JSON，HTML/CSS/JS 由可信模板产出（CSP 不变）。
# ---------------------------------------------------------------------------

MECHANISM_DEMO = {
    "shape": "mechanism",
    "participants": [
        {"id": "client", "name": "客户端", "sub": "发起连接"},
        {"id": "server", "name": "服务端", "sub": "被动打开"},
    ],
    "messages": [
        {"from": "client", "to": "server", "label": "SYN seq=x"},
        {"from": "server", "to": "client", "label": "SYN+ACK seq=y ack=x+1"},
        {"from": "client", "to": "server", "label": "ACK ack=y+1"},
    ],
    "states": [
        {"after": 1, "values": {"client": "SYN_SENT", "server": "SYN_RCVD"}},
        {"after": 3, "values": {"client": "ESTABLISHED", "server": "ESTABLISHED"}},
    ],
    "verdicts": [
        {"after": 0, "text": "握手要同步初始序列号并确认双向可收发", "tone": "ok"},
        {"after": 3, "text": "三步完成，双向通道才可用", "tone": "ok"},
    ],
}

MECHANISM_RESPONSE = {
    "title": "三次握手",
    "summaryMarkdown": "## 三次握手\n\n双方交换并确认初始序列号 [原文 p.3]。",
    "textAlternative": "TCP 三次握手：客户端发 SYN，服务端回 SYN+ACK，客户端回 ACK，双方进入 ESTABLISHED。",
    "complexity": "interactive",
    "steps": [
        {"label": "SYN", "text": "客户端发起连接。", "page": 3},
        {"label": "SYN+ACK", "text": "服务端回应并确认。", "page": 3},
        {"label": "ACK", "text": "客户端确认。", "page": 3},
    ],
    "demo": MECHANISM_DEMO,
}

#: 上一版（#435 之前）的冻结脚本摘要：它只能翻页，是这次被替换的那条。
#: 已上线的缓存行里写的就是它，所以它仍必须是**已知**的旧脚本，否则读完变静态。
PAGING_ONLY_SCRIPT_SHA256 = (
    "3e224cdb40877dea36e201d4721f5d01e3099f41b78457362aae51e88b01037f"
)


def _copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _model_json(response: dict) -> str:
    return json.dumps(response, ensure_ascii=False)


def _mechanism_response(*, demo: dict | None = None, steps: Any = "keep") -> dict:
    response = _copy(MECHANISM_RESPONSE)
    if demo is not None:
        response["demo"] = demo
    if steps != "keep":
        response.pop("steps", None)
        if steps is not None:
            response["steps"] = steps
    return response


def _mutated_demo(mutate) -> dict:
    demo = _copy(MECHANISM_DEMO)
    mutate(demo)
    return demo


def _one_participant(demo: dict) -> None:
    demo["participants"] = demo["participants"][:1]


def _too_many_participants(demo: dict) -> None:
    demo["participants"] += [
        {"id": f"relay-{index}", "name": f"中继 {index}"} for index in range(4)
    ]


def _unknown_message_target(demo: dict) -> None:
    demo["messages"][0]["to"] = "gateway"


def _one_message(demo: dict) -> None:
    demo["messages"] = demo["messages"][:1]


def _too_many_messages(demo: dict) -> None:
    demo["messages"] += [_copy(demo["messages"][0]) for _ in range(6)]


def _state_after_out_of_range(demo: dict) -> None:
    demo["states"][1]["after"] = len(demo["messages"]) + 1


def _state_for_unknown_participant(demo: dict) -> None:
    demo["states"][0]["values"]["gateway"] = "UPDATING"


def _verdict_with_unknown_tone(demo: dict) -> None:
    demo["verdicts"][0]["tone"] = "danger"


def _verdict_after_out_of_range(demo: dict) -> None:
    demo["verdicts"][1]["after"] = len(demo["messages"]) + 6


def _too_many_verdicts(demo: dict) -> None:
    demo["verdicts"] += [
        {"after": 1, "text": f"补充判断 {index}", "tone": "warn"} for index in range(4)
    ]


INVALID_MECHANISM_MUTATIONS = [
    pytest.param(_one_participant, id="one-participant"),
    pytest.param(_too_many_participants, id="too-many-participants"),
    pytest.param(_unknown_message_target, id="unknown-message-target"),
    pytest.param(_one_message, id="one-message"),
    pytest.param(_too_many_messages, id="too-many-messages"),
    pytest.param(_state_after_out_of_range, id="state-after-out-of-range"),
    pytest.param(_state_for_unknown_participant, id="state-unknown-participant"),
    pytest.param(_verdict_with_unknown_tone, id="verdict-unknown-tone"),
    pytest.param(_verdict_after_out_of_range, id="verdict-after-out-of-range"),
    pytest.param(_too_many_verdicts, id="too-many-verdicts"),
]


@pytest.mark.parametrize("shape", ["process", "trace", "relation", "typo"])
def test_demo_shape_outside_the_demo_contract_is_recorded_not_silent(shape: str) -> None:
    """把通用场景类名或错字写进 demo.shape 时，不能无告警地当 steps。"""
    response = _mechanism_response(steps=[
        {"label": "一", "text": "第一步。", "page": None},
        {"label": "二", "text": "第二步。", "page": None},
    ])
    response["demo"] = {"shape": shape}

    data = explainer._parse_model_response(_model_json(response))

    assert data["demoShape"] == explainer.DEMO_SHAPE_STEPS
    assert data["demo"] is None
    assert data["demoFallbackReason"] == "demo:unknown-shape"
    assert len(data["steps"]) == 2


@pytest.mark.parametrize("demo", ["mechanism", [], 7])
def test_non_object_demo_is_recorded_as_unknown_shape(demo) -> None:
    response = _mechanism_response(steps=[
        {"label": "一", "text": "第一步。", "page": None},
        {"label": "二", "text": "第二步。", "page": None},
    ])
    response["demo"] = demo

    data = explainer._parse_model_response(_model_json(response))

    assert data["demoShape"] == explainer.DEMO_SHAPE_STEPS
    assert data["demo"] is None
    assert data["demoFallbackReason"] == "demo:unknown-shape"
    assert len(data["steps"]) == 2


def test_mechanism_demo_is_parsed_within_the_bounded_contract() -> None:
    data = explainer._parse_model_response(_model_json(MECHANISM_RESPONSE))

    assert data["demoShape"] == explainer.DEMO_SHAPE_MECHANISM
    assert data["demoFallbackReason"] is None
    demo = data["demo"]
    assert [participant["id"] for participant in demo["participants"]] == [
        "client",
        "server",
    ]
    assert [message["label"] for message in demo["messages"]] == [
        "SYN seq=x",
        "SYN+ACK seq=y ack=x+1",
        "ACK ack=y+1",
    ]
    assert demo["states"][0] == {
        "after": 1,
        "values": {"client": "SYN_SENT", "server": "SYN_RCVD"},
    }
    assert demo["verdicts"][0]["tone"] == "ok"


def test_mechanism_demo_text_is_truncated_to_the_field_limits() -> None:
    demo = _copy(MECHANISM_DEMO)
    demo["participants"][0]["name"] = "客" * 40
    demo["participants"][0]["sub"] = "起" * 60
    demo["messages"][0]["label"] = "S" * 120
    demo["messages"][0]["note"] = "N" * 400
    demo["states"][0]["values"]["client"] = "A" * 60
    demo["verdicts"][0]["text"] = "判" * 400

    data = explainer._parse_model_response(_model_json(_mechanism_response(demo=demo)))

    assert data["demoShape"] == explainer.DEMO_SHAPE_MECHANISM
    parsed = data["demo"]
    assert len(parsed["participants"][0]["name"]) == 24
    assert len(parsed["participants"][0]["sub"]) == 32
    assert len(parsed["messages"][0]["label"]) == 60
    assert len(parsed["messages"][0]["note"]) == 160
    assert len(parsed["states"][0]["values"]["client"]) == 20
    assert len(parsed["verdicts"][0]["text"]) == 240


@pytest.mark.parametrize("mutate", INVALID_MECHANISM_MUTATIONS)
def test_invalid_mechanism_demo_degrades_to_steps(mutate) -> None:
    """降级，不是 502：用户的演示请求不能因为模型少画一根线就失败。"""
    response = _mechanism_response(demo=_mutated_demo(mutate))

    data = explainer._parse_model_response(_model_json(response))

    assert data["demoShape"] == explainer.DEMO_SHAPE_STEPS
    assert data["demo"] is None
    assert data["demoFallbackReason"].startswith("mechanism:")
    assert len(data["steps"]) == 3


def test_invalid_mechanism_without_steps_degrades_to_summary_text() -> None:
    response = _mechanism_response(demo=_mutated_demo(_one_participant), steps=None)

    parsed = explainer._parse_model_response(_model_json(response))

    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "mechanism:participants"
    assert parsed["steps"] == []
    assert parsed["visualization"] is None


def test_model_prompts_carry_the_mechanism_example_and_the_judgement() -> None:
    """判据在提示词里，不在代码里猜：涉及时序 / 状态 / 参数必须用 mechanism。"""
    for prompt in (explainer._MODEL_PROMPT, explainer._NO_MATERIAL_MODEL_PROMPT):
        assert '"shape": "mechanism"' in prompt
        assert '"participants"' in prompt
        assert '"messages"' in prompt
        assert '"states"' in prompt
        assert "涉及时序" in prompt
        assert "状态迁移" in prompt
        assert "必须用 mechanism" in prompt
        assert "2..5" in prompt
        assert "2..8" in prompt


def test_every_explainer_prompt_requires_fenced_code_inside_summary_markdown() -> None:
    prompts = (
        explainer._MODEL_PROMPT,
        explainer._NO_MATERIAL_MODEL_PROMPT,
        explainer._SHORT_MODEL_PROMPT,
        explainer._SHORT_NO_MATERIAL_MODEL_PROMPT,
        explainer._STEPS_ONLY_PROMPT,
        explainer._STEPS_ONLY_NO_MATERIAL_PROMPT,
    )
    for prompt in prompts:
        assert "外层 JSON 不使用 Markdown 代码围栏" in prompt
        assert "summaryMarkdown 里的代码示例或算法代码必须写成" in prompt
        assert "```语言 围栏代码块并闭合围栏" in prompt
        assert "不得写成缩进段落或行内文本" in prompt


def test_fenced_code_in_summary_markdown_survives_generation_unchanged(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fenced = (
        "## 二叉树遍历\n\n"
        "```python\n"
        "def inorder(root):\n"
        "    if root is None:\n"
        "        return []\n"
        "    return inorder(root.left) + [root.val] + inorder(root.right)\n"
        "```"
    )
    response = {**STATIC_RESPONSE, "summaryMarkdown": fenced}
    _stub_model(monkeypatch, [response])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    document = result["artifact"]["document"]
    assert document["summaryMarkdown"] == fenced
    assert "```python" in document["summaryMarkdown"]


def test_demo_shape_is_part_of_the_cache_key(db_path: Path) -> None:
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )

    steps_key = explainer._demo_cache_key(binding, explainer.DEMO_SHAPE_STEPS)
    mechanism_key = explainer._demo_cache_key(binding, explainer.DEMO_SHAPE_MECHANISM)

    assert steps_key != mechanism_key
    assert steps_key.startswith(f"{explainer._artifact_id_for(binding)}:")
    # 同一 shape 重启后仍是同一个键：id 是确定性的，不掺时间或随机数。
    assert (
        explainer._demo_cache_key(binding, explainer.DEMO_SHAPE_MECHANISM)
        == mechanism_key
    )


def test_pre_mechanism_cached_rows_stay_inside_the_trusted_script_set() -> None:
    """The real 3e224cdb paging-only bytes (pre-#435 cache) are accepted and
    projected; forged bytes derived from them still degrade to html:untrusted."""
    legacy_script = _legacy_fixture("paging_only_script_3e224cdb.js")
    digest = hashlib.sha256(legacy_script.encode("utf-8")).hexdigest()
    assert digest == PAGING_ONLY_SCRIPT_SHA256
    assert digest in explainer._TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256

    html = _trusted_html()
    legacy_html = html.replace(explainer._EXECUTABLE_SCRIPT, legacy_script, 1)
    assert legacy_html != html
    stored = {
        "document": {
            "complexity": "interactive",
            "summaryMarkdown": "## 旧版翻页讲解\n\n旧缓存 [原文 p.3]。",
            "html": legacy_html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        }
    }
    wired = explainer._wire_document(stored)
    assert wired["complexity"] == "interactive"
    assert wired["demoFallbackReason"] is None
    assert wired["html"] == html

    forged_html = html.replace(
        explainer._EXECUTABLE_SCRIPT, legacy_script + "\n// forged", 1
    )
    degraded = explainer._wire_document(
        {"document": {**stored["document"], "html": forged_html}}
    )
    assert degraded["complexity"] == "static_card"
    assert degraded["demoFallbackReason"] == "html:untrusted"


def test_previous_steps_runtime_bytes_stay_projected_for_cached_rows() -> None:
    """The 722c6c4d steps bytes from the previous release are real bytes that a
    cached row still projects instead of degrading to html:untrusted."""
    legacy_script = _legacy_fixture("demo_script_722c6c4d.js")
    digest = hashlib.sha256(legacy_script.encode("utf-8")).hexdigest()
    assert digest == "722c6c4de458b98e60c6f5c1bf7460018e3f7ba21abe997aa9e1aeef87ca52b8"
    assert digest in explainer._TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256

    html = _trusted_html()
    legacy_html = html.replace(explainer._EXECUTABLE_SCRIPT, legacy_script, 1)
    assert legacy_html != html
    stored = {
        "document": {
            "complexity": "interactive",
            "summaryMarkdown": "## 旧版交互讲解\n\n旧缓存 [原文 p.3]。",
            "html": legacy_html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        }
    }
    wired = explainer._wire_document(stored)
    assert wired["complexity"] == "interactive"
    assert wired["demoFallbackReason"] is None
    assert wired["html"] == html

    forged_html = html.replace(
        explainer._EXECUTABLE_SCRIPT, legacy_script + "\n// forged", 1
    )
    degraded = explainer._wire_document(
        {"document": {**stored["document"], "html": forged_html}}
    )
    assert degraded["complexity"] == "static_card"
    assert degraded["demoFallbackReason"] == "html:untrusted"


def test_previous_style_bytes_stay_accepted_for_cached_rows() -> None:
    """The 8672b2a5 style bytes are real previous bytes: cached HTML still passes
    the trusted style gate; altered style bytes are still refused."""
    legacy_style = _legacy_fixture("style_8672b2a5.css")
    digest = hashlib.sha256(legacy_style.encode("utf-8")).hexdigest()
    assert digest == "8672b2a587ddeb91abf5389e5de2e334ac9383a743aa6087cdba2ee05361581e"
    assert digest == explainer_document.TRUSTED_STYLE_PREVIOUS_SHA256

    html = _trusted_html()
    legacy_style_html = html.replace(
        f"<style>{explainer.trusted_style()}</style>",
        f"<style>{legacy_style}</style>",
        1,
    )
    assert legacy_style_html != html
    explainer.validate_interactive_html(legacy_style_html)
    with pytest.raises(ValueError, match="固定可信样式"):
        explainer.validate_interactive_html(
            legacy_style_html.replace(
                legacy_style, legacy_style + "body{background:red}", 1
            )
        )


def test_generation_persists_a_mechanism_demo_with_a_matching_message_count(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [MECHANISM_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["demoShape"] == "mechanism"
    assert result["demoFallbackReason"] is None
    document = result["artifact"]["document"]
    assert document["demoShape"] == "mechanism"
    assert document["complexity"] == "interactive"
    html = document["html"]
    explainer.validate_interactive_html(html)
    assert html.count('id="msg-') == len(MECHANISM_DEMO["messages"])
    assert html.count('data-after="') == len(MECHANISM_DEMO["messages"])
    assert 'min="0"' in html
    assert f'max="{len(MECHANISM_DEMO["messages"])}"' in html
    assert "SYN+ACK seq=y ack=x+1" in html
    assert 'id="state-client"' in html
    assert 'id="state-server"' in html
    # verdicts 与 states 随滑杆由冻结脚本渲染，数据在 JSON 节点里。
    assert "三步完成，双向通道才可用" in html


def test_generation_degrades_an_invalid_mechanism_to_the_steps_template(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(
        monkeypatch,
        [_mechanism_response(demo=_mutated_demo(_unknown_message_target))],
    )

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"].startswith("mechanism:")
    document = result["artifact"]["document"]
    assert document["demoShape"] == "steps"
    assert document["demoFallbackReason"] == result["demoFallbackReason"]
    html = document["html"]
    explainer.validate_interactive_html(html)
    assert 'min="1"' in html
    assert 'id="msg-' not in html

    # 读回同一条行：降级结果与原因一起留在缓存里，GET 不改写。
    read = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert read["demoShape"] == "steps"
    assert read["demoFallbackReason"] == result["demoFallbackReason"]


def test_mechanism_html_escapes_model_text_and_refuses_markup() -> None:
    """模型只给数据：标签里写 <script>/<img onerror> 只能变成文字。"""
    demo = _copy(MECHANISM_DEMO)
    demo["participants"][0]["name"] = "<b>客户端</b>"
    demo["messages"][0]["label"] = "<script>alert(1)</script>"
    demo["messages"][1]["note"] = "<img onerror=alert(2)>"
    demo["verdicts"][0]["text"] = "<script>alert(3)</script>"

    data = explainer._parse_model_response(_model_json(_mechanism_response(demo=demo)))
    assert data["demoShape"] == "mechanism"

    html = render_mechanism_html(
        title=data["title"],
        summary=data["summaryMarkdown"],
        demo=data["demo"],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
    )

    explainer.validate_interactive_html(html)
    assert "<script>alert" not in html
    assert "<img onerror" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;img onerror=alert(2)&gt;" in html
    # JSON 数据节点同样不允许提前闭合 script 元素。
    assert "\\u003cscript" in html


DNS_FIVE_PARTICIPANT_DEMO = {
    "shape": "mechanism",
    "participants": [
        {"id": "client", "name": "浏览器/应用中转", "sub": "发起解析请求"},
        {"id": "resolver", "name": "递归解析器", "sub": "缓存与转发查询"},
        {"id": "root", "name": "根服务器", "sub": "指向 .com 顶级域"},
        {"id": "tld", "name": ".com 顶级域", "sub": "返回权威服务器地址"},
        {"id": "auth", "name": "权威服务器", "sub": "返回最终 A 记录"},
    ],
    "messages": [
        {"from": "client", "to": "resolver", "label": "查询 example.com"},
        {"from": "resolver", "to": "root", "label": "com 的权威服务器在哪"},
        {"from": "root", "to": "resolver", "label": "去问 .com 顶级域"},
        {"from": "resolver", "to": "tld", "label": "example.com 的权威服务器"},
        {"from": "tld", "to": "resolver", "label": "权威服务器地址"},
        {"from": "resolver", "to": "auth", "label": "查询 example.com 的 A 记录"},
        {"from": "auth", "to": "resolver", "label": "A 记录 93.184.216.34"},
    ],
    "states": [
        {"after": 1, "values": {"client": "查询中", "resolver": "待转发"}},
        {"after": 2, "values": {"resolver": "问根"}},
        {"after": 5, "values": {"resolver": "问权威"}},
        {"after": 7, "values": {"client": "拿到地址", "resolver": "缓存结果"}},
    ],
    "verdicts": [
        {"after": 0, "text": "五方各管一段：浏览器发问，递归解析器逐层找人", "tone": "ok"},
        {"after": 7, "text": "递归解析器替客户端跑完全程，最终带回 A 记录", "tone": "ok"},
    ],
}


def test_dns_five_participant_mechanism_parses_and_renders_readable_lanes() -> None:
    data = explainer._parse_model_response(
        _model_json(_mechanism_response(demo=DNS_FIVE_PARTICIPANT_DEMO))
    )

    assert data["demoShape"] == explainer.DEMO_SHAPE_MECHANISM
    assert data["demoFallbackReason"] is None
    demo = data["demo"]
    assert [participant["id"] for participant in demo["participants"]] == [
        "client",
        "resolver",
        "root",
        "tld",
        "auth",
    ]
    assert len(demo["participants"]) == 5

    html = render_mechanism_html(
        title="DNS 递归解析",
        summary="## DNS 递归解析\n\n五个参与者逐层查询。",
        demo=demo,
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
    )

    explainer.validate_interactive_html(html)
    assert html.count('id="msg-') == 7
    for participant in demo["participants"]:
        assert participant["name"] in html
        assert participant["sub"] in html
        assert f'id="state-{participant["id"]}"' in html
    rects = re.findall(r'<rect x="(\d+)"[^>]*width="124"', html)
    assert len(rects) == 5
    xs = sorted(int(x) for x in rects)
    assert xs[0] >= 0 and xs[-1] + 124 <= 720
    assert all(xs[i + 1] - (xs[i] + 124) >= 20 for i in range(len(xs) - 1))


def test_six_participant_mechanism_is_still_rejected() -> None:
    demo = _copy(DNS_FIVE_PARTICIPANT_DEMO)
    demo["participants"].append({"id": "cdn", "name": "CDN 节点"})

    data = explainer._parse_model_response(_model_json(_mechanism_response(demo=demo)))

    assert data["demoShape"] == explainer.DEMO_SHAPE_STEPS
    assert data["demo"] is None
    assert data["demoFallbackReason"] == "mechanism:participants"
    assert len(data["steps"]) == 3


def test_mechanism_demo_without_steps_still_builds_a_static_fallback(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [_mechanism_response(steps=None)])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["demoShape"] == "mechanism"
    blocks = result["artifact"]["document"]["fallbackBlocks"]
    joined = "\n".join(
        str(block.get("props", {}).get("text") or block.get("text") or "")
        for block in blocks
    )
    assert "SYN+ACK seq=y ack=x+1" in joined


def test_steps_shape_is_recorded_and_stays_a_cache_hit(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )
    assert first["demoShape"] == "steps"
    assert first["demoFallbackReason"] is None
    html = first["artifact"]["document"]["html"]
    explainer.validate_interactive_html(html)
    assert 'min="1"' in html
    assert 'id="msg-' not in html

    again = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 1
    assert again["status"] == "cache_hit"
    assert again["demoShape"] == "steps"


def _write_pre_mechanism_row(db_path: Path) -> None:
    """写出一行「上一版」的缓存：interactive + steps，且没有 demoShape。"""
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )
    explainer._store_explainer(
        binding=binding,
        complexity=explainer.COMPLEXITY_INTERACTIVE,
        title=UNIT_TITLE,
        summary_markdown=f"## {UNIT_TITLE}\n\n旧版翻页演示。",
        html=explainer._render_interactive_html(
            title=UNIT_TITLE,
            summary="旧版翻页演示。",
            steps=[{"label": "步骤一", "text": "旧版只翻页。", "page": None}],
            snapshot_template=explainer.SNAPSHOT_TEMPLATE,
        ),
        fallback_blocks=[
            {"id": "el_summary", "component": "markdown", "props": {"text": "旧版翻页演示。"}}
        ],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
        provenance=explainer.PROVENANCE_MODEL,
        db_path=db_path,
    )


def test_force_interactive_replaces_a_pre_mechanism_row_once(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧的翻页演示不能被「命中」挡住：force 一次换成机制图，之后才命中。"""
    _write_pre_mechanism_row(db_path)
    model = _stub_model(monkeypatch, [MECHANISM_RESPONSE])

    upgraded = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 1
    assert upgraded["status"] == "regenerated"
    assert upgraded["demoShape"] == "mechanism"
    assert upgraded["artifact"]["document"]["demoShape"] == "mechanism"

    again = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 1
    assert again["status"] == "cache_hit"
    assert again["demoShape"] == "mechanism"


def test_mechanism_demo_on_a_static_card_row_never_claims_an_iframe(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型自相矛盾（mechanism 却给 static_card）不能变成 500，也不能假装交互。"""
    response = _mechanism_response()
    response["complexity"] = "static_card"
    _stub_model(monkeypatch, [response])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["complexity"] == "static_card"
    assert result["demoShape"] == "steps"
    document = result["artifact"]["document"]
    assert document["html"] == ""
    assert document["demoShape"] == "steps"


def test_provider_failure_retries_without_the_mechanism_contract(monkeypatch) -> None:
    """A provider that 502s on the richer prompt must still produce an explanation.

    Measured 2026-12-04 (#438 soak): the gateway answered 502 for 45 of 45 rounds
    with the mechanism contract, while the same material with the pre-#435 prompt
    succeeded in 12 s. Failing the whole explainer there is the wrong trade: the
    mechanism demo is the upgrade, the explanation is the product.
    """
    from app.services import interactive_explainer_service as svc

    prompts: list[str] = []

    class _Client:
        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            prompts.append(question)
            if len(prompts) == 1:
                raise svc.LLMRequestError("HTTP 502：Provider 请求失败。")
            return json.dumps(
                {
                    "title": "三次握手",
                    "summaryMarkdown": "让双方确认各自的初始序列号。[原文 p.1]",
                    "complexity": "static_card",
                    "steps": [{"label": "结论", "text": "确认 ISN。", "page": 1}],
                },
                ensure_ascii=False,
            )

    monkeypatch.setattr(svc.model_access, "require_client", lambda **_kwargs: (_Client(), "test"))

    data = svc._call_model(
        {"unit": {"title": "三次握手", "body": "材料"}, "materialScope": "material"},
        force_interactive=False,
        db_path=Path("unused.sqlite3"),
    )

    assert data["title"] == "三次握手"
    assert len(prompts) == 2, "the retry must happen exactly once"
    # The retry drops the mechanism contract, which is the part the provider choked on.
    assert "mechanism" not in prompts[1]


def test_both_attempts_failing_surfaces_the_provider_error(monkeypatch) -> None:
    from app.services import interactive_explainer_service as svc

    class _Client:
        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            raise svc.LLMRequestError("HTTP 502：Provider 请求失败。")

    monkeypatch.setattr(svc.model_access, "require_client", lambda **_kwargs: (_Client(), "test"))

    with pytest.raises(svc.ExplainerError) as excinfo:
        svc._call_model(
            {"unit": {"title": "三次握手", "body": "材料"}, "materialScope": "material"},
            force_interactive=False,
            db_path=Path("unused.sqlite3"),
        )
    assert excinfo.value.code == "PROVIDER_UNAVAILABLE"


def test_an_unreadable_answer_retries_the_contract_with_a_shorter_answer(monkeypatch) -> None:
    """The 2026-12-12 real runs: the mechanism answer arrived as unreadable JSON.

    Both runs recorded ``retry:invalid_model_response`` and served a steps panel,
    so the reader lost the mechanism demo after one bad answer. A retry that
    drops the contract cannot fix a reply that was too large to arrive whole: the
    contract stays and the answer it asks for gets smaller.
    """
    from app.services import interactive_explainer_service as svc

    prompts: list[str] = []

    class _Client:
        last_response_metadata = {
            "finishReason": "length",
            "tokenUsage": {"completion_tokens": 6000},
        }

        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            prompts.append(question)
            if len(prompts) == 1:
                return '{"title": "三次握手", "summaryMarkdown": "双方交换'
            return _model_json(MECHANISM_RESPONSE)

    monkeypatch.setattr(svc.model_access, "require_client", lambda **_kwargs: (_Client(), "test"))

    data = svc._call_model(
        {"unit": {"title": "三次握手", "body": "材料"}, "materialScope": "material"},
        force_interactive=False,
        db_path=Path("unused.sqlite3"),
    )

    assert len(prompts) == 2, "one attempt, one retry: the count does not grow"
    assert prompts[1] != prompts[0]
    assert "mechanism" in prompts[1], "the retry keeps the contract"
    assert "<=300 字" in prompts[1], "the retry bounds the answer"
    assert "2..3 条" in prompts[1], "steps shrink with it"
    assert data["demoShape"] == "mechanism"
    assert data["demoFallbackReason"] is None


def test_a_failed_answer_logs_the_providers_own_verdict(monkeypatch, caplog) -> None:
    """Telling a cut-off answer from a broken one must not need a re-run (#522)."""
    from app.services import interactive_explainer_service as svc

    class _Client:
        last_response_metadata = {
            "finishReason": "length",
            "tokenUsage": {"completion_tokens": 6000},
        }

        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            return '{"title": "三次握手", "summaryMarkdown": "双方交换'

    monkeypatch.setattr(svc.model_access, "require_client", lambda **_kwargs: (_Client(), "test"))

    with caplog.at_level(logging.WARNING), pytest.raises(svc.ExplainerError):
        svc._call_model(
            {"unit": {"title": "三次握手", "body": "材料"}, "materialScope": "material"},
            force_interactive=False,
            db_path=Path("unused.sqlite3"),
        )

    assert "finish_reason=length" in caplog.text
    assert "completion_tokens=6000" in caplog.text




def test_truncated_explanation_retries_with_a_short_interactive_answer(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.llm_client import LLMTruncatedError

    model = _stub_model(monkeypatch, [LLMTruncatedError(), MECHANISM_RESPONSE])
    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )

    assert len(model.calls) == 2
    assert "mechanism" in model.calls[1][0]
    assert "<=300 字" in model.calls[1][0]
    assert result["artifact"]["document"]["demoShape"] == "mechanism"
    assert result["demoFallbackReason"] is None


def test_a_failed_mechanism_attempt_is_recorded_as_the_rows_degradation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(
        monkeypatch,
        [explainer.LLMRequestError("HTTP 502：Provider 请求失败。"), INTERACTIVE_RESPONSE],
    )

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )

    assert len(model.calls) == 2, "one mechanism attempt, one steps-only retry"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "retry:provider"
    document = result["artifact"]["document"]
    assert document["demoFallbackReason"] == "retry:provider"


def test_a_degraded_row_is_retried_on_the_next_explicit_request(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _stub_model(
        monkeypatch,
        [
            explainer.LLMRequestError("HTTP 502：Provider 请求失败。"),
            INTERACTIVE_RESPONSE,
            MECHANISM_RESPONSE,
        ],
    )

    first = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert first["demoShape"] == "steps"

    second = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 3
    assert second["status"] == "regenerated"
    assert second["demoShape"] == "mechanism"
    assert second["demoFallbackReason"] is None


def test_explainer_asks_for_a_budget_big_enough_for_a_structured_answer(monkeypatch) -> None:
    """#438 soak: 6 of 11 real explainer calls came back truncated mid-JSON.

    1518 of the 2400 completion tokens went to reasoning before any JSON was
    emitted, and 17 more calls died at exactly the 30.1s client default while a
    direct replay of the same prompt took 31.4s. Both are budget bugs: the call
    must ask for more room than the generic default.
    """
    from app.services import interactive_explainer_service as svc

    seen: dict[str, object] = {}

    class _Client:
        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            seen.update(kwargs)
            return json.dumps(
                {
                    "title": "三次握手",
                    "summaryMarkdown": "正文 [原文 p.1]",
                    "complexity": "static_card",
                    "steps": [{"label": "结论", "text": "确认 ISN。", "page": 1}],
                },
                ensure_ascii=False,
            )

    monkeypatch.setattr(svc.model_access, "require_client", lambda **_kwargs: (_Client(), "test"))

    svc._call_model(
        {"unit": {"title": "三次握手", "body": "材料"}, "materialScope": "material"},
        force_interactive=False,
        db_path=Path("unused.sqlite3"),
    )

    assert seen["budget"] is model_budget.EXPLAINER
    assert model_budget.EXPLAINER.max_tokens >= 6000
    assert model_budget.EXPLAINER.timeout_seconds >= 120


def test_a_truncated_first_answer_retries_with_a_shorter_answer(monkeypatch) -> None:
    """A parse failure retries exactly once, and the retry still owes a demo.

    #444 only retried on client exceptions, so the 6 truncated answers it met in
    the soak still ended as a 502 for the user. The retry that fixes a truncated
    answer is a smaller answer under the same contract; the model may still
    answer ``steps``, and that stays an honest degradation with a reason.
    """
    from app.services import interactive_explainer_service as svc

    calls: list[str] = []

    class _Client:
        def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
            calls.append(question)
            if len(calls) == 1:
                return '{"title": "三次握手", "summaryMarkdown": "正文停在字符串中'
            return json.dumps(
                {
                    "title": "三次握手",
                    "summaryMarkdown": "正文 [原文 p.1]",
                    "complexity": "static_card",
                    "steps": [{"label": "结论", "text": "确认 ISN。", "page": 1}],
                },
                ensure_ascii=False,
            )

    monkeypatch.setattr(svc.model_access, "require_client", lambda **_kwargs: (_Client(), "test"))

    data = svc._call_model(
        {"unit": {"title": "三次握手", "body": "材料"}, "materialScope": "material"},
        force_interactive=False,
        db_path=Path("unused.sqlite3"),
    )

    assert len(calls) == 2
    assert "mechanism" in calls[1]
    assert data["title"] == "三次握手"
    assert data["demoShape"] == "steps"
    assert data["demoFallbackReason"] == "retry:invalid_model_response"


# ---------------------------------------------------------------------------
# The param demo (#456): the slider *is* a coefficient
#
# 用户的判断：「这个滑杆有什么用啊？你应该产生那种二元函数……X 轴、对称轴、顶点。」
# 两种旧形态对数学内容没有信息增量：steps 翻页，mechanism 推报文。第三种形态拖的
# 是系数：曲线、顶点、对称轴、判别式、根在同一帧重算重画。算术归我们，模型只给
# family 与参数范围 —— 语言模型做算术就是把错的事实教给用户。
# ---------------------------------------------------------------------------

QUADRATIC_PARAM_DEMO = {
    "shape": "param",
    "family": "quadratic",
    "params": [
        {"id": "a", "label": "a", "min": -3, "max": 3, "step": 0.1, "value": 1},
        {"id": "h", "label": "h", "min": -5, "max": 5, "step": 0.1, "value": 0},
        {"id": "k", "label": "k", "min": -5, "max": 5, "step": 0.1, "value": 0},
    ],
    "readouts": ["vertex", "axis", "roots", "discriminant", "yIntercept"],
    "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
}

PARAM_RESPONSE = {
    "title": "二次函数的顶点式",
    "summaryMarkdown": "## 二次函数的顶点式\n\ny = a(x−h)² + k 里，h 管左右，k 管上下，a 决定开口 [原文 p.4]。",
    "textAlternative": "二次函数 y = a(x−h)² + k 的顶点是 (h, k)，a 决定开口方向，判别式决定实根个数。",
    "complexity": "interactive",
    "steps": [
        {"label": "顶点式", "text": "y = a(x−h)² + k 的顶点是 (h, k)。", "page": 4},
        {"label": "开口", "text": "a > 0 开口向上，a < 0 开口向下。", "page": 4},
        {"label": "判别式", "text": "展开后 Δ = b² − 4ac 决定实根个数。", "page": 4},
    ],
    "demo": QUADRATIC_PARAM_DEMO,
}


def _param_response(*, demo: dict | None = None, steps: Any = "keep") -> dict:
    response = _copy(PARAM_RESPONSE)
    if demo is not None:
        response["demo"] = demo
    if steps != "keep":
        response.pop("steps", None)
        if steps is not None:
            response["steps"] = steps
    return response


def _mutated_param_demo(mutate) -> dict:
    demo = _copy(QUADRATIC_PARAM_DEMO)
    mutate(demo)
    return demo


def _param_by_id(demo: dict, param_id: str) -> dict:
    return next(param for param in demo["params"] if param["id"] == param_id)


def _start_at_zero(demo: dict) -> None:
    _param_by_id(demo, "a")["value"] = 0


def _missing_family(demo: dict) -> None:
    demo.pop("family")


def _unknown_family(demo: dict) -> None:
    demo["family"] = "cubic"


def _five_params(demo: dict) -> None:
    demo["params"] += [
        {"id": "p", "label": "p", "min": -1, "max": 1, "step": 0.1, "value": 0},
        {"id": "q", "label": "q", "min": -1, "max": 1, "step": 0.1, "value": 0},
    ]


def _missing_k(demo: dict) -> None:
    demo["params"] = [param for param in demo["params"] if param["id"] != "k"]


def _reversed_range(demo: dict) -> None:
    _param_by_id(demo, "h")["min"] = 5


def _value_outside_range(demo: dict) -> None:
    _param_by_id(demo, "k")["value"] = 40


def _zero_step(demo: dict) -> None:
    _param_by_id(demo, "a")["step"] = 0


def _unknown_readout(demo: dict) -> None:
    demo["readouts"] = ["vertex", "slope"]


def _inverted_domain(demo: dict) -> None:
    demo["domain"]["xMin"] = 9


INVALID_PARAM_MUTATIONS = [
    pytest.param(_start_at_zero, id="initial-a-is-zero"),
    pytest.param(_missing_family, id="missing-family"),
    pytest.param(_unknown_family, id="unknown-family"),
    pytest.param(_five_params, id="five-params"),
    pytest.param(_missing_k, id="missing-k"),
    pytest.param(_reversed_range, id="reversed-range"),
    pytest.param(_value_outside_range, id="value-outside-range"),
    pytest.param(_zero_step, id="zero-step"),
    pytest.param(_unknown_readout, id="unknown-readout"),
    pytest.param(_inverted_domain, id="inverted-domain"),
]


def _param_html(*, a: float, h: float, k: float) -> str:
    """Render one param page for an explicit starting triple (no model involved)."""
    demo = _copy(QUADRATIC_PARAM_DEMO)
    _param_by_id(demo, "a")["value"] = a
    _param_by_id(demo, "h")["value"] = h
    _param_by_id(demo, "k")["value"] = k
    parsed = explainer.parse_demo(demo)[0]
    assert parsed is not None
    return render_param_html(
        title="二次函数的顶点式",
        summary="y = a(x−h)² + k",
        demo=parsed,
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
    )


def test_param_demo_is_parsed_within_the_bounded_contract() -> None:
    data = explainer._parse_model_response(_model_json(PARAM_RESPONSE))

    assert data["demoShape"] == explainer.DEMO_SHAPE_PARAM
    assert data["demoFallbackReason"] is None
    demo = data["demo"]
    assert demo["family"] == "quadratic"
    # 参数的顺序归 family，不归模型：同一份回答必须产出同一份字节。
    assert [param["id"] for param in demo["params"]] == ["a", "h", "k"]
    assert demo["params"][0] == {
        "id": "a",
        "label": "a",
        "min": -3.0,
        "max": 3.0,
        "step": 0.1,
        "value": 1.0,
    }
    # 读数顺序是模型选的（这里照抄工单里的顺序），只有内容受白名单约束。
    assert demo["readouts"] == QUADRATIC_PARAM_DEMO["readouts"]
    assert set(demo["readouts"]) == set(PARAM_READOUTS)
    assert demo["domain"] == {"xMin": -8.0, "xMax": 8.0, "yMin": -8.0, "yMax": 8.0}


def test_param_demo_defaults_readouts_and_domain_when_omitted() -> None:
    demo = _copy(QUADRATIC_PARAM_DEMO)
    demo.pop("readouts")
    demo.pop("domain")

    parsed = explainer.parse_demo(demo)[0]

    assert parsed is not None
    assert parsed["readouts"] == list(PARAM_READOUTS)
    assert parsed["domain"]["xMin"] == -8.0


@pytest.mark.parametrize("mutate", INVALID_PARAM_MUTATIONS)
def test_invalid_param_demo_degrades_to_steps(mutate) -> None:
    """降级，不是 502：演示画不出来时用户仍要拿到讲解。"""
    data = explainer._parse_model_response(
        _model_json(_param_response(demo=_mutated_param_demo(mutate)))
    )

    assert data["demoShape"] == explainer.DEMO_SHAPE_STEPS
    assert data["demo"] is None
    assert data["demoFallbackReason"].startswith("param:")
    assert len(data["steps"]) == 3


def test_invalid_param_without_steps_degrades_to_summary_text() -> None:
    response = _param_response(demo=_mutated_param_demo(_missing_family), steps=None)

    parsed = explainer._parse_model_response(_model_json(response))

    assert parsed["demoShape"] == "steps"
    assert parsed["demoFallbackReason"] == "param:family"
    assert parsed["steps"] == []
    assert parsed["visualization"] is None


#: The acceptance case from the ticket: a = −2, h = 3, k = −1. Every number below
#: is computed independently of the implementation (vertex form, expanded form and
#: the quadratic formula), so a shared mistake cannot make both agree.
def test_param_html_carries_independently_computed_readings() -> None:
    a, h, k = -2.0, 3.0, -1.0
    b = -2 * a * h
    c = a * h**2 + k
    discriminant = b**2 - 4 * a * c

    html = _param_html(a=a, h=h, k=k)

    assert b == 12 and c == -19 and discriminant == -8  # noqa: PLR2004 - the premise
    assert "顶点 (3, -1)" in html
    assert "x = 3" in html
    assert "Δ = -8" in html
    assert "(0, -19)" in html
    assert "无实根" in html  # Δ < 0, so there is no real root to draw
    assert 'id="param-vertex"' in html
    assert 'id="param-symmetry-line"' in html
    # 一个滑杆一个参数，键盘可用（原生 range）。
    assert html.count('type="range"') == len(QUADRATIC_PARAM_DEMO["params"])
    assert 'aria-label="参数 a"' in html


def test_param_html_draws_both_roots_when_they_exist() -> None:
    # y = (x)² − 4 → Δ = 16, roots ±2 (independently: x² = 4).
    html = _param_html(a=1.0, h=0.0, k=-4.0)

    assert "Δ = 16" in html
    assert "x₁ = -2, x₂ = 2" in html
    assert 'id="param-roots" visibility="visible"' in html
    assert 'id="param-root-1-label"' in html


def test_param_readings_state_that_a_zero_is_not_a_quadratic() -> None:
    """拖动跨过 a = 0 是滑杆的意义；那一帧必须说清楚，而不是画一条假曲线。"""
    from app.services import explainer_param_demo as param

    readings = param.quadratic_readings({"a": 0, "h": 2, "k": 3})

    assert readings["isQuadratic"] is False
    assert readings["roots"] == []
    assert param.readout_value("vertex", readings) == "—"
    assert param.readout_value("discriminant", readings) == "—"
    assert param.readout_value("yIntercept", readings) == "(0, 3)"
    assert "不是二次函数" in param.notice_text(readings)
    assert "y = 3" in param.notice_text(readings)
    assert param.notice_text(param.quadratic_readings({"a": 1, "h": 0, "k": 2})) == ""
    assert 'a = 0：这不是二次函数' in explainer.EXECUTABLE_SCRIPT

def test_param_math_in_the_frozen_script_matches_the_python_owner() -> None:
    """两份实现（Python 与冻结脚本）只有在被测试顶住时才允许同时存在。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen script's param math")

    from app.services import explainer_param_demo as param

    script = explainer.EXECUTABLE_SCRIPT
    start = script.index("// --- param math")
    end = script.index("// --- end param math ---")
    block = script[start:end]
    cases = [
        {"a": 1, "h": 0, "k": 0},
        {"a": -2, "h": 3, "k": -1},
        {"a": 1, "h": 0, "k": -4},
        {"a": -1, "h": 2, "k": 0},
        {"a": 0, "h": 2, "k": 3},
        {"a": 0.5, "h": -1.5, "k": 2.25},
    ]
    program = (
        block
        + "\nvar cases = "
        + json.dumps(cases)
        + ";\nconsole.log(JSON.stringify(cases.map(function (values) {"
        + " var readings = paramReadings(values);"
        + " return { readings: readings,"
        + " text: readings.roots.map(fmtNumber).concat([fmtNumber(readings.discriminant),"
        + " fmtNumber(readings.c), fmtNumber(readings.vertex[1])]) }; })));\n"
    )
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr

    for values, page in zip(cases, json.loads(result.stdout)):
        expected = param.quadratic_readings(values)
        assert page["readings"] == json.loads(json.dumps(expected))
        assert page["text"] == [
            *(param.format_number(root) for root in expected["roots"]),
            param.format_number(expected["discriminant"]),
            param.format_number(expected["c"]),
            param.format_number(expected["vertex"][1]),
        ]


def test_model_prompts_carry_the_param_example_and_the_judgement() -> None:
    """判据在提示词里：数学/函数 → param，时序 → mechanism，纯定义 → steps。"""
    for prompt in (explainer._MODEL_PROMPT, explainer._NO_MATERIAL_MODEL_PROMPT):
        assert '"shape": "param"' in prompt
        assert '"family": "quadratic"' in prompt
        assert '"readouts"' in prompt
        assert "必须用 param" in prompt
        assert "必须用 mechanism" in prompt
        # 模型不许自己算：字段名照抄，数值归页面。
        assert "不要自己算顶点" in prompt
        assert '"id": "a"' in prompt
        assert '"id": "h"' in prompt
        assert '"id": "k"' in prompt


def test_generation_persists_a_param_demo_with_the_same_parameter_count(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(monkeypatch, [PARAM_RESPONSE])

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["demoShape"] == "param"
    assert result["demoFamily"] == "quadratic"
    assert result["demoFallbackReason"] is None
    document = result["artifact"]["document"]
    assert document["demoShape"] == "param"
    assert document["demoFamily"] == "quadratic"
    assert document["demoShapeVersion"] == DEMO_CAPABILITY_VERSION
    html = document["html"]
    explainer.validate_interactive_html(html)
    assert html.count('type="range"') == len(QUADRATIC_PARAM_DEMO["params"])
    assert 'id="param-vertex"' in html
    assert 'id="param-symmetry-line"' in html
    # 读数首屏就有真数：a = 1, h = 0, k = 0 → 顶点 (0, 0)、对称轴 x = 0、Δ = 0。
    assert "顶点 (0, 0)" in html
    assert "x = 0" in html
    assert "Δ = 0" in html
    assert "x = 0（重根）" in html
    # 几何只在一处：数据节点里的 geom 就是渲染用的那组常量。
    from app.services import explainer_param_demo as param

    data_node = json.loads(
        html.split('<script type="application/json" id="explainer-data">')[1].split(
            "</script>"
        )[0]
    )
    assert data_node["geom"] == param.PARAM_GEOMETRY
    assert [param_part["id"] for param_part in data_node["demo"]["params"]] == [
        "a",
        "h",
        "k",
    ]
    assert list(data_node["demo"]["params"][0]) == [
        "id",
        "label",
        "min",
        "max",
        "step",
        "value",
    ]


def test_generation_degrades_an_invalid_param_demo_to_the_steps_template(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_model(
        monkeypatch, [_param_response(demo=_mutated_param_demo(_unknown_family))]
    )

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, db_path=db_path
    )

    assert result["status"] == "generated"
    assert result["demoShape"] == "steps"
    assert result["demoFallbackReason"] == "param:family"
    document = result["artifact"]["document"]
    assert document["demoShape"] == "steps"
    assert document["demoFamily"] is None
    assert 'id="param-curve"' not in document["html"]

    read = explainer.get_unit_explanation(learning_unit_id=UNIT_ID, db_path=db_path)
    assert read["demoShape"] == "steps"
    assert read["demoFallbackReason"] == "param:family"


def test_param_demo_cache_key_carries_the_family(db_path: Path) -> None:
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )

    quadratic = explainer._demo_cache_key(
        binding, explainer.DEMO_SHAPE_PARAM, "quadratic", explainer.DEMO_CAPABILITY_VERSION
    )

    assert quadratic == (
        f"{explainer._artifact_id_for(binding)}:{explainer.DEMO_SHAPE_PARAM}"
        f"|quadratic|{explainer.DEMO_CAPABILITY_VERSION}"
    )
    # 形态、family、构建版本各占一格：任何一个不同都不是同一个命中键。
    assert quadratic != explainer._demo_cache_key(binding, explainer.DEMO_SHAPE_PARAM)
    assert quadratic != explainer._demo_cache_key(
        binding, explainer.DEMO_SHAPE_MECHANISM, "quadratic"
    )
    assert quadratic != explainer._demo_cache_key(
        binding, explainer.DEMO_SHAPE_PARAM, "quadratic", explainer.DEMO_CAPABILITY_VERSION - 1
    )


def test_force_interactive_upgrades_a_row_from_a_build_without_the_param_shape(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧构建渲染的行不能像以前那样被当成「已经是交互演示」永远命中。"""
    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )
    monkeypatch.setattr(explainer, "DEMO_CAPABILITY_VERSION", 2)
    explainer._store_explainer(
        binding=binding,
        complexity=explainer.COMPLEXITY_INTERACTIVE,
        title=UNIT_TITLE,
        summary_markdown=f"## {UNIT_TITLE}\n\n上一版的机制图。",
        html=explainer._render_interactive_html(
            title=UNIT_TITLE,
            summary="上一版的机制图。",
            steps=[{"label": "步骤一", "text": "上一版只有翻页。", "page": None}],
            snapshot_template=explainer.SNAPSHOT_TEMPLATE,
        ),
        fallback_blocks=[
            {"id": "el_summary", "component": "markdown", "props": {"text": "上一版。"}}
        ],
        snapshot_template=explainer.SNAPSHOT_TEMPLATE,
        provenance=explainer.PROVENANCE_MODEL,
        db_path=db_path,
        demo_shape=explainer.DEMO_SHAPE_STEPS,
    )
    monkeypatch.setattr(
        explainer, "DEMO_CAPABILITY_VERSION", explainer.DEMO_CAPABILITY_VERSION + 1
    )
    model = _stub_model(monkeypatch, [PARAM_RESPONSE])

    upgraded = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )

    assert len(model.calls) == 1
    assert upgraded["status"] == "regenerated"
    assert upgraded["demoShape"] == "param"

    again = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )
    assert len(model.calls) == 1
    assert again["status"] == "cache_hit"
    assert again["demoShape"] == "param"


def test_chapter_points_carry_no_source_bullets(db_path: Path) -> None:
    """The chapter's own bullets must not double up in the explainer prompt (#524 O3).

    ``difficulties_json`` stores the source line verbatim (``- 位移…``), and the
    chapter text renders each point as ``- {point}``. Without the shared cleaning
    rule the model reads ``- - 位移…``, i.e. Markdown for a nested list. Same rule
    as the question prompt, so it is asserted on the context the model receives.
    """

    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE learning_units SET key_points_json = '[]', difficulties_json = ?"
            " WHERE id = ?",
            (
                json.dumps(
                    ["- 位移与路程的区别容易混淆", "* 注意单位换算", ""],
                    ensure_ascii=False,
                ),
                UNIT_ID,
            ),
        )

    binding = explainer._resolve_binding(
        learning_unit_id=UNIT_ID, study_thread_id=None, db_path=db_path
    )
    context = explainer._model_context(binding["unit"], db_path=db_path)

    # Each point is its own prompt block, so the section is blank-line separated.
    section = context.split("## 要点\n\n", 1)[1].split("\n\n## ", 1)[0]
    assert section.split("\n\n") == ["- 位移与路程的区别容易混淆", "- 注意单位换算"]
    # The source's own markers are gone, so no block reads as a nested list.
    assert "- - " not in context
    assert "- * " not in context


# ---------------------------------------------------------------------------
# Cache identity and generation turns (#576)
# ---------------------------------------------------------------------------

#: A second, unrelated chapter. Its id is arbitrary; what matters is that it is a
#: different chapter, so nothing about it depends on the first one being done.
DOC_B = "doc-explainer-b"
UNIT_B = "doc-explainer-rev1-lu-00082"
UNIT_B_TITLE = "归并排序的合并步"


def _insert_second_unit(path: Path) -> None:
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (DOC_B, "资料二", "资料二.md", "/tmp/资料二.md", 5, "ready", "t", "t", "rev1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                UNIT_B,
                DOC_B,
                UNIT_B_TITLE,
                "把两段有序序列合并成一段。",
                json.dumps(["比较两段的首元素"], ensure_ascii=False),
                json.dumps(["相等时取左边"], ensure_ascii=False),
                json.dumps(UNIT_SOURCE_REFS, ensure_ascii=False),
                "rev1",
                "active",
                "t",
                "t",
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?, ?, 3, 3, ?, ?, 20, 't')",
            ("chunk-b-1", DOC_B, UNIT_B_TITLE, "比较中点后缩小到左半或右半。取中点是唯一的一步。"),
        )


class _BlockingModel:
    """A model that parks the first chapter inside the call until released."""

    def __init__(self, *, block_title: str, response: dict) -> None:
        self.calls: list[tuple[str, str]] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self._block_title = block_title
        self._response = response

    def answer_with_context(self, *, question: str, context: str, **kwargs) -> str:
        self.calls.append((question, context))
        if self._block_title in context:
            self.entered.set()
            assert self.release.wait(30), "the test never released the blocked model"
        return json.dumps(self._response, ensure_ascii=False)


def test_a_slow_chapter_does_not_block_another_chapter(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One chapter's model call must not make another chapter wait.

    Generation used to run inside one of 64 shared shard locks, so any chapter
    that hashed to the same shard waited out the whole model call — the only long
    part of the request. Two different chapters are two different chapters.
    """
    _insert_second_unit(db_path)
    model = _BlockingModel(block_title=UNIT_TITLE, response=INTERACTIVE_RESPONSE)
    monkeypatch.setattr(model_access, "require_client", lambda **_kwargs: (model, "fake"))
    monkeypatch.setattr(
        model_access,
        "resolve",
        lambda: model_access.ModelAccess(ready=True, client=model, provenance="fake"),
    )

    with ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(
            explainer.get_or_generate_unit_explanation,
            learning_unit_id=UNIT_ID,
            db_path=db_path,
        )
        assert model.entered.wait(30), "the first chapter never reached the model"
        fast = pool.submit(
            explainer.get_or_generate_unit_explanation,
            learning_unit_id=UNIT_B,
            db_path=db_path,
        )
        try:
            second = fast.result(timeout=15)
        finally:
            model.release.set()
        first = slow.result(timeout=30)

    assert first["status"] == "generated"
    assert second["status"] == "generated", "the second chapter waited for the first"
    assert second["artifact"]["artifactId"] != first["artifact"]["artifactId"]
    assert len(model.calls) == 2


def test_the_no_material_cache_follows_the_thread_revision(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rewritten problem statement gets a new explanation, not the old one.

    The no-material cache was keyed by the thread id alone, so the explanation of
    the problem statement the learner had already replaced stayed a 0-token hit
    forever. The thread's own row is the content in that mode (#576).
    """
    _insert_thread(db_path)
    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE, NO_MATERIAL_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert first["status"] == "generated"
    replay = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert replay["status"] == "cache_hit"
    assert len(model.calls) == 1

    # The learner rewrites the intent: the thread row's guarded revision moves.
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET revision = revision + 1, problem_statement = ?"
            " WHERE id = ?",
            ("子网掩码和 CIDR 前缀长度是什么关系？", THREAD_ID),
        )

    rewritten = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert rewritten["status"] == "generated"
    assert rewritten["artifact"]["artifactId"] != first["artifact"]["artifactId"]
    assert len(model.calls) == 2
    # The new request was generated from the current text, not replayed.
    assert "CIDR" in model.calls[1][1]


def _static_document() -> dict[str, Any]:
    return {
        "complexity": explainer.COMPLEXITY_STATIC,
        "materialScope": explainer.MATERIAL_SCOPE_MATERIAL,
        "summaryMarkdown": "## 二分查找的边界\n\n另一台机器写的静态卡片 [原文 p.3]。",
        "html": "",
        "fallbackBlocks": [],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "provenance": explainer.PROVENANCE_MODEL,
    }


def test_losing_the_insert_race_keeps_the_explicit_interactive_request(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cross-process race must not turn "转为可交互演示" back into a static card.

    The winner of the INSERT is re-read so a benign race is not a 500, but that
    winner answered a request that did **not** force interactivity. Reporting it
    as ``cache_hit`` told the client its explicit request was applied while the
    row was still a static card (#576).
    """
    import sqlite3 as sqlite_module

    _stub_model(monkeypatch, [INTERACTIVE_RESPONSE])
    original = artifact_service.create_artifact

    def racing_create(**kwargs):
        # The other process installed a static card under the same id first.
        original(
            **{
                **kwargs,
                "document": _static_document(),
                "raw": _static_document()["summaryMarkdown"],
            }
        )
        raise sqlite_module.IntegrityError("UNIQUE constraint failed: artifacts.id")

    monkeypatch.setattr(artifact_service, "create_artifact", racing_create)

    result = explainer.get_or_generate_unit_explanation(
        learning_unit_id=UNIT_ID, force_interactive=True, db_path=db_path
    )

    assert result["status"] == "regenerated"
    assert result["complexity"] == explainer.COMPLEXITY_INTERACTIVE
    assert result["artifact"]["revision"] == 2
    assert result["artifact"]["document"]["complexity"] == explainer.COMPLEXITY_INTERACTIVE
    # The archived revision still holds what the other process wrote.
    archived = artifact_service.get_artifact(
        result["artifact"]["artifactId"], revision=1, db_path=db_path
    )
    assert archived["document"]["complexity"] == explainer.COMPLEXITY_STATIC


def _create_legacy_no_material_row(
    db_path: Path, *, revision: int = 1, title: str = "旧版讲解"
) -> dict[str, Any]:
    document = {
        "complexity": explainer.COMPLEXITY_STATIC,
        "materialScope": explainer.MATERIAL_SCOPE_NONE,
        "summaryMarkdown": f"## {title}\n\n这不是来自你的资料：旧版缓存。",
        "html": "",
        "fallbackBlocks": [
            {
                "id": "el_summary",
                "component": "markdown",
                "props": {"text": "旧版缓存。"},
            }
        ],
        "stateSnapshotTemplate": explainer.SNAPSHOT_TEMPLATE,
        "provenance": explainer.PROVENANCE_MODEL,
    }
    return artifact_service.create_artifact(
        kind="interactive_html",
        title=title,
        document=document,
        raw=document["summaryMarkdown"],
        sources=[{"kind": "study_thread", "id": THREAD_ID}],
        catalog_version=explainer.EXPLAINER_CATALOG_VERSION,
        schema_version=explainer.EXPLAINER_SCHEMA_VERSION,
        artifact_id=explainer._legacy_artifact_id(THREAD_ID, revision),
        db_path=db_path,
    )


def test_no_material_explanation_survives_thread_state_revision_bump(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A challenge or checkpoint state bump must not hide the current explanation."""
    _insert_thread(db_path)
    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET revision = revision + 1,"
            " checkpoint_summary = ?, next_action = ? WHERE id = ?",
            ("已完成第一题", "继续下一题", THREAD_ID),
        )
    before = checkpointed_bytes(db_path)

    read = explainer.get_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    cached = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert read["status"] == "cache_hit"
    assert read["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert cached["status"] == "cache_hit"
    assert cached["artifact"]["artifactId"] == first["artifact"]["artifactId"]
    assert len(model.calls) == 1
    assert checkpointed_bytes(db_path) == before


def test_no_material_draft_change_isolates_the_previous_explanation(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real teaching-content changes get a new identity even without a revision bump."""
    _insert_thread(db_path)
    _insert_draft_note(db_path, note_id=DRAFT_NOTE_ID, body=DRAFT_BODY)
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET note_id = ? WHERE id = ?",
            (DRAFT_NOTE_ID, THREAD_ID),
        )
    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE, NO_MATERIAL_RESPONSE])

    first = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    with database.connection(db_path) as conn:
        conn.execute(
            "INSERT INTO note_revisions (note_id, revision, title, body_markdown,"
            " idempotency_key, request_fingerprint, created_at)"
            " VALUES (?, ?, ?, ?, NULL, NULL, ?)",
            (DRAFT_NOTE_ID, 2, "新草稿", "我的草稿：CIDR 前缀长度是什么？", "t2"),
        )
        conn.execute(
            "UPDATE notes SET current_revision = 2, updated_at = ? WHERE id = ?",
            ("t2", DRAFT_NOTE_ID),
        )

    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"

    second = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert second["status"] == "generated"
    assert second["artifact"]["artifactId"] != first["artifact"]["artifactId"]
    assert len(model.calls) == 2
    assert "CIDR" in model.calls[1][1]


def test_legacy_no_material_row_is_recovered_and_regenerated(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old revision-keyed row recovers read-only when the content still matches."""
    from app.services import study_thread_service

    _insert_thread(db_path)
    legacy = _create_legacy_no_material_row(db_path, revision=1)
    study_thread_service.update_thread(
        THREAD_ID,
        db_path=db_path,
        idempotency_key="state-only-recover-1",
        expected_thread_revision=1,
        checkpoint_summary="状态更新",
    )
    _refuse_model(monkeypatch)

    read = explainer.get_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    cached = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )

    assert read["status"] == "cache_hit"
    assert read["artifact"]["artifactId"] == legacy["artifactId"]
    assert cached["status"] == "cache_hit"
    assert cached["artifact"]["artifactId"] == legacy["artifactId"]

    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE])
    regenerated = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, regenerate=True, db_path=db_path
    )
    assert regenerated["status"] == "regenerated"
    assert regenerated["artifact"]["artifactId"] == legacy["artifactId"]
    assert regenerated["artifact"]["revision"] == 2
    assert regenerated["artifact"]["document"]["threadContentFingerprint"]
    assert len(model.calls) == 1
    again = explainer.get_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert again["artifact"]["artifactId"] == legacy["artifactId"]
    assert again["artifact"]["revision"] == 2


def test_legacy_no_material_row_without_receipt_is_not_recovered_after_content_change(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a receipt snapshot there is no proof the old content is current."""
    _insert_thread(db_path)
    legacy = _create_legacy_no_material_row(db_path, revision=1)
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET problem_statement = ?, revision = 2 WHERE id = ?",
            ("子网掩码和 CIDR 前缀长度是什么关系？", THREAD_ID),
        )
    _refuse_model(monkeypatch)

    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"

    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE])
    generated = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert generated["status"] == "generated"
    assert generated["artifact"]["artifactId"] != legacy["artifactId"]
    assert len(model.calls) == 1


def test_legacy_no_material_row_without_receipt_is_not_recovered_even_if_unchanged(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No receipt means the content match cannot be proven, so the old row is refused."""
    _insert_thread(db_path)
    _create_legacy_no_material_row(db_path, revision=1)
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET revision = 2 WHERE id = ?", (THREAD_ID,)
        )
    _refuse_model(monkeypatch)

    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"


def test_legacy_no_material_row_is_not_recovered_after_content_change(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old cache of replaced teaching content must not masquerade as current."""
    from app.services import study_thread_service

    _insert_thread(db_path)
    legacy = _create_legacy_no_material_row(db_path, revision=1)
    study_thread_service.update_thread(
        THREAD_ID,
        db_path=db_path,
        idempotency_key="rewrite-topic-1",
        expected_thread_revision=1,
        problem_statement="子网掩码和 CIDR 前缀长度是什么关系？",
    )
    _refuse_model(monkeypatch)

    with pytest.raises(explainer.ExplainerError) as excinfo:
        explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"

    model = _stub_model(monkeypatch, [NO_MATERIAL_RESPONSE])
    generated = explainer.get_or_generate_unit_explanation(
        study_thread_id=THREAD_ID, db_path=db_path
    )
    assert generated["status"] == "generated"
    assert generated["artifact"]["artifactId"] != legacy["artifactId"]
    assert len(model.calls) == 1


def test_legacy_no_material_row_survives_update_thread_state_change(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A state-only update_thread receipt still proves the old content is current."""
    from app.services import study_thread_service

    _insert_thread(db_path)
    legacy = _create_legacy_no_material_row(db_path, revision=1)
    study_thread_service.update_thread(
        THREAD_ID,
        db_path=db_path,
        idempotency_key="state-only-1",
        expected_thread_revision=1,
        checkpoint_summary="已完成第一题",
    )
    _refuse_model(monkeypatch)

    read = explainer.get_unit_explanation(study_thread_id=THREAD_ID, db_path=db_path)

    assert read["status"] == "cache_hit"
    assert read["artifact"]["artifactId"] == legacy["artifactId"]
