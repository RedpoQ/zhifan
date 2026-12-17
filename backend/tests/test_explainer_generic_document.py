"""Document-gate, compatibility and generation-seam tests for #132."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from app.services import explainer_document, explainer_generic_generation, explainer_projection
from app.services import model_budget
from app.services.explainer_demo_contract import (
    parse_mechanism_demo,
    parse_param_demo,
)
from app.services.explainer_demo_script import EXECUTABLE_SCRIPT
from app.services.explainer_demo_templates import (
    SNAPSHOT_TEMPLATE,
    render_mechanism_html,
    render_param_html,
    render_steps_html,
)
from app.services.explainer_generic_generation import (
    GENERIC_GENERATION_PROMPT,
    generate_generic,
    generate_generic_with_configured_model,
    parse_generic_response,
)
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT
from app.services.explainer_generic_templates import (
    build_generic_document,
    generic_trusted_style,
)
from tests.explainer_generic_samples import (
    DNS_MODEL_RESPONSE,
    MODEL_RESPONSES,
    PROCESS_MODES_MODEL_RESPONSE,
    SUPPLY_DEMAND_MODEL_RESPONSE,
    TRACE_ARRAY_MODEL_RESPONSE,
    VECTOR_MODEL_RESPONSE,
)

_DATA_NODE_RE = re.compile(
    r'(<script type="application/json" id="explainer-data">)(.*?)(</script>)',
    re.DOTALL,
)


def _relation_document() -> dict:
    payload = parse_generic_response(MODEL_RESPONSES[2])
    return build_generic_document(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        summary_markdown=payload["summaryMarkdown"],
        scene=payload["scene"],
    )


def _replace_data_node(html: str, data: object) -> str:
    match = _DATA_NODE_RE.search(html)
    assert match is not None
    raw = json.dumps(data, ensure_ascii=False)
    raw = raw.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return html[: match.start(2)] + raw + html[match.end(2) :]


def test_generic_document_passes_without_a_new_demo_shape() -> None:
    for raw in MODEL_RESPONSES:
        payload = parse_generic_response(raw)
        document = build_generic_document(
            title=payload["title"],
            summary=payload["summaryMarkdown"],
            summary_markdown=payload["summaryMarkdown"],
            scene=payload["scene"],
            material_scope="none",
            fallback_blocks=[{"kind": "text", "text": "静态回退"}],
        )
        assert document.get("demoShape") is None
        assert document["materialScope"] == "none"
        explainer_document.validate_explainer_document(document)


def test_generic_document_rejects_empty_summary_markdown() -> None:
    payload = parse_generic_response(DNS_MODEL_RESPONSE)
    document = build_generic_document(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        summary_markdown="   ",
        scene=payload["scene"],
    )
    with pytest.raises(ValueError, match="summaryMarkdown"):
        explainer_document.validate_explainer_document(document)


@pytest.mark.parametrize(
    ("tamper", "match"),
    [
        (
            lambda html: html.replace(
                '<meta http-equiv="Content-Security-Policy" '
                f'content="{explainer_document.CONTENT_SECURITY_POLICY}">\n',
                "",
            ),
            "缺少 Content-Security-Policy meta",
        ),
        (
            lambda html: html.replace(
                f'content="{explainer_document.CONTENT_SECURITY_POLICY}"',
                'content="default-src *"',
            ),
            "与可信策略不一致",
        ),
        (
            lambda html: html.replace(
                f'<meta http-equiv="Content-Security-Policy" '
                f'content="{explainer_document.CONTENT_SECURITY_POLICY}">',
                f'<meta http-equiv="Content-Security-Policy" '
                f'content="{explainer_document.CONTENT_SECURITY_POLICY}">'
                f'<meta http-equiv="Content-Security-Policy" '
                f'content="{explainer_document.CONTENT_SECURITY_POLICY}">',
                1,
            ),
            "只能出现一次",
        ),
        (
            lambda html: html.replace(
                "</body>",
                '<img src="https://evil.example/x.png"></body>',
                1,
            ),
            "不允许的标签",
        ),
        (
            lambda html: html.replace(
                "</body>",
                '<script src="https://evil.example/x.js"></script></body>',
                1,
            ),
            "不允许属性 src",
        ),
        (
            lambda html: html.replace(GENERIC_EXECUTABLE_SCRIPT, "void 0;", 1),
            "固定可信脚本",
        ),
        (
            lambda html: html.replace(
                "button:hover{border-color:var(--v2-accent);color:var(--v2-accent)}",
                "button:hover{border-color:var(--v2-accent);color:var(--v2-accent)}"
                "body{background:red}",
            ),
            "固定可信样式",
        ),
        (
            lambda html: html.replace(
                f"<style>{generic_trusted_style()}</style>", "", 1
            ),
            "必须且只能有一个 <style> 元素",
        ),
        (
            lambda html: _replace_data_node(
                html,
                {
                    **json.loads(_DATA_NODE_RE.search(html).group(2)),
                    "kind": "chart",
                },
            ),
            "generic explainer-data 不合法",
        ),
        (
            lambda html: _replace_data_node(
                html,
                {
                    **json.loads(_DATA_NODE_RE.search(html).group(2)),
                    "runtime": "other-runtime",
                },
            ),
            "generic explainer-data 不合法",
        ),
        (
            lambda html: html[: _DATA_NODE_RE.search(html).start(2)]
            + "not-json"
            + html[_DATA_NODE_RE.search(html).end(2) :],
            "合法 JSON",
        ),
        (
            lambda html: _replace_data_node(
                html,
                {
                    "title": "旧数据",
                    "steps": [{"label": "a", "text": "b", "page": None}],
                },
            ),
            "generic explainer-data 不合法",
        ),
    ],
)
def test_tampered_generic_html_is_refused(tamper, match: str) -> None:
    html = _relation_document()["html"]
    explainer_document.validate_interactive_html(html)
    with pytest.raises(ValueError, match=match):
        explainer_document.validate_interactive_html(tamper(html))


def test_generic_document_rejects_a_mismatched_runtime_script() -> None:
    document = _relation_document()
    tampered = document["html"].replace(
        GENERIC_EXECUTABLE_SCRIPT, EXECUTABLE_SCRIPT, 1
    )
    document = {**document, "html": tampered}
    with pytest.raises(ValueError):
        explainer_document.validate_explainer_document(document)


def test_legacy_steps_document_still_passes_the_same_gate() -> None:
    html = render_steps_html(
        title="二分查找",
        summary="取中点比较",
        steps=[
            {"label": "取中点", "text": "计算中点。", "page": 3},
            {"label": "缩小", "text": "区间减半。", "page": 3},
        ],
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    explainer_document.validate_interactive_html(html)
    document = {
        "complexity": "static_card",
        "summaryMarkdown": "## 二分查找\n\n静态摘要。",
        "html": html,
        "fallbackBlocks": [],
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
    }
    explainer_document.validate_explainer_document(document)


def test_legacy_mechanism_and_param_documents_still_pass_the_same_gate() -> None:
    mechanism_demo = parse_mechanism_demo(
        {
            "participants": [
                {"id": "client", "name": "客户端"},
                {"id": "server", "name": "服务端"},
            ],
            "messages": [
                {"from": "client", "to": "server", "label": "SYN"},
                {"from": "server", "to": "client", "label": "SYN+ACK"},
            ],
            "states": [{"after": 1, "values": {"client": "SYN_SENT"}}],
            "verdicts": [],
        }
    )
    mechanism_html = render_mechanism_html(
        title="握手",
        summary="三次握手",
        demo=mechanism_demo,
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    explainer_document.validate_interactive_html(mechanism_html)
    param_demo = parse_param_demo(
        {
            "family": "quadratic",
            "params": [
                {"id": "a", "label": "a", "min": -3, "max": 3, "step": 0.1, "value": 1},
                {"id": "h", "label": "h", "min": -5, "max": 5, "step": 0.1, "value": 0},
                {"id": "k", "label": "k", "min": -5, "max": 5, "step": 0.1, "value": 0},
            ],
            "readouts": ["vertex", "axis"],
            "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
        }
    )
    param_html = render_param_html(
        title="抛物线",
        summary="拖参数看图像",
        demo=param_demo,
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    explainer_document.validate_interactive_html(param_html)
    for html, demo_shape, family in (
        (mechanism_html, "mechanism", None),
        (param_html, "param", "quadratic"),
    ):
        document = {
            "complexity": "interactive",
            "summaryMarkdown": "## 摘要\n\n内容。",
            "html": html,
            "fallbackBlocks": [],
            "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
            "demoShape": demo_shape,
            "demoShapeVersion": 3,
        }
        if family is not None:
            document["demoFamily"] = family
        explainer_document.validate_explainer_document(document)


def test_legacy_document_without_style_is_refused() -> None:
    html = render_steps_html(
        title="二分查找",
        summary="取中点比较",
        steps=[{"label": "取中点", "text": "计算中点。", "page": None}],
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    without_style = html.replace(
        f"<style>{explainer_document.trusted_style()}</style>", "", 1
    )
    assert "<style>" not in without_style
    with pytest.raises(ValueError, match="必须且只能有一个 <style> 元素"):
        explainer_document.validate_interactive_html(without_style)


def test_legacy_script_and_style_freezes_are_not_relaxed() -> None:
    html = render_steps_html(
        title="二分查找",
        summary="取中点比较",
        steps=[{"label": "取中点", "text": "计算中点。", "page": None}],
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    with pytest.raises(ValueError, match="固定可信脚本"):
        explainer_document.validate_interactive_html(
            html.replace(EXECUTABLE_SCRIPT, "void 0;", 1)
        )
    with pytest.raises(ValueError):
        explainer_document.validate_interactive_html(
            html.replace(EXECUTABLE_SCRIPT, GENERIC_EXECUTABLE_SCRIPT, 1)
        )
    with pytest.raises(ValueError, match="固定可信样式"):
        explainer_document.validate_interactive_html(
            html.replace(
                "button:hover{border-color:var(--v2-accent);color:var(--v2-accent)}",
                "body{background:red}",
            )
        )


class _FakeClient:
    def __init__(self, raw: str) -> None:
        self.raw = raw
        self.calls: list[dict] = []

    def answer_with_context(
        self, *, question: str, context: str, budget: object, **_kwargs: object
    ) -> str:
        self.calls.append(
            {"question": question, "context": context, "budget": budget}
        )
        return self.raw


def test_generation_seam_reuses_the_explainer_budget() -> None:
    client = _FakeClient(DNS_MODEL_RESPONSE)
    result = generate_generic(
        client,
        prompt=GENERIC_GENERATION_PROMPT,
        context="DNS 解析资料上下文",
    )
    assert result["kind"] == "process"
    assert result["title"] == "DNS 解析过程"
    assert len(result["scene"]["entities"]) == 5
    assert len(client.calls) == 1
    assert client.calls[0]["budget"] is model_budget.EXPLAINER
    assert client.calls[0]["question"] == GENERIC_GENERATION_PROMPT
    assert client.calls[0]["context"] == "DNS 解析资料上下文"


def test_generation_seam_resolves_the_configured_client(monkeypatch) -> None:
    client = _FakeClient(MODEL_RESPONSES[1])
    monkeypatch.setattr(
        explainer_generic_generation.model_access,
        "require_client",
        lambda conversation_id=None: (client, "desktop-profile"),
    )
    result = generate_generic_with_configured_model(
        prompt=GENERIC_GENERATION_PROMPT,
        context="二分查找上下文",
    )
    assert result["kind"] == "trace"
    assert result["provenance"] == "desktop-profile"
    assert client.calls[0]["budget"] is model_budget.EXPLAINER


def test_generation_parser_accepts_fenced_json_and_refuses_bad_answers() -> None:
    fenced = "```json\n" + MODEL_RESPONSES[2] + "\n```"
    parsed = parse_generic_response(fenced)
    assert parsed["kind"] == "relation"
    for bad in (
        "",
        "not json",
        json.dumps({"summaryMarkdown": "x", "scene": {"kind": "process"}}),
        json.dumps({"title": "x", "summaryMarkdown": "y", "scene": {"kind": "chart"}}),
        json.dumps({"title": "x", "summaryMarkdown": "y", "scene": None}),
        json.dumps(
            {
                "title": "x" * 201,
                "summaryMarkdown": "y",
                "scene": {"kind": "chart"},
            }
        ),
    ):
        with pytest.raises(ValueError):
            parse_generic_response(bad)



_EXPLAINER_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "explainer"
_LEGACY_GENERIC_SCRIPT_SHA256 = (
    "9ba9acafdd237f8a15ab84091e8472796e79f7c09df0c54ae40ad4a56b6c8514"
)
_LEGACY_STYLE_SHA256 = (
    "8672b2a587ddeb91abf5389e5de2e334ac9383a743aa6087cdba2ee05361581e"
)


def _legacy_fixture(name: str) -> str:
    return (_EXPLAINER_FIXTURES / name).read_text(encoding="utf-8")


def test_previous_generic_runtime_bytes_stay_accepted_for_cached_rows() -> None:
    """Cached rows carry the real 9ba9acaf script bytes; validation and the
    read projection must accept those exact bytes instead of degrading them."""
    legacy_script = _legacy_fixture("generic_script_9ba9acaf.js")
    digest = hashlib.sha256(legacy_script.encode("utf-8")).hexdigest()
    assert digest == _LEGACY_GENERIC_SCRIPT_SHA256
    assert digest in explainer_document.GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256

    document = _relation_document()
    legacy_html = document["html"].replace(
        GENERIC_EXECUTABLE_SCRIPT, legacy_script, 1
    )
    assert legacy_html != document["html"]
    legacy_document = {**document, "html": legacy_html}
    explainer_document.validate_explainer_document(legacy_document)

    # The cache read path keeps the legacy row interactive and unchanged.
    assert explainer_projection.project_known_script(legacy_html) == legacy_html
    wired = explainer_projection.wire_document({"document": legacy_document})
    assert wired["complexity"] == "interactive"
    assert wired["demoFallbackReason"] is None
    assert wired["html"] == legacy_html

    # Forged bytes beyond the known legacy digest are still refused and degrade.
    forged_html = document["html"].replace(
        GENERIC_EXECUTABLE_SCRIPT, legacy_script + "\n// forged", 1
    )
    with pytest.raises(ValueError, match="固定可信脚本"):
        explainer_document.validate_interactive_html(forged_html)
    assert explainer_projection.project_known_script(forged_html) == ""
    degraded = explainer_projection.wire_document(
        {"document": {**document, "html": forged_html}}
    )
    assert degraded["complexity"] == "static_card"
    assert degraded["demoFallbackReason"] == "html:untrusted"


def test_previous_style_bytes_stay_accepted_for_generic_rows() -> None:
    """Real 8672b2a5 style bytes from the previous release still pass; altered
    style bytes are still refused."""
    legacy_style = _legacy_fixture("style_8672b2a5.css")
    digest = hashlib.sha256(legacy_style.encode("utf-8")).hexdigest()
    assert digest == _LEGACY_STYLE_SHA256
    assert digest == explainer_document.TRUSTED_STYLE_PREVIOUS_SHA256

    document = _relation_document()
    legacy_html = document["html"].replace(
        f"<style>{generic_trusted_style()}</style>",
        f"<style>{legacy_style}</style>",
        1,
    )
    assert legacy_html != document["html"]
    explainer_document.validate_explainer_document({**document, "html": legacy_html})
    with pytest.raises(ValueError, match="固定可信样式"):
        explainer_document.validate_interactive_html(
            legacy_html.replace(
                legacy_style, legacy_style + "body{background:red}", 1
            )
        )


def test_885_runtime_bytes_stay_accepted_for_cached_rows() -> None:
    """Rows cached before #886 carry the real 240856d0 bytes; validation and
    the read projection keep them interactive instead of degrading them."""
    legacy_script = _legacy_fixture("generic_script_240856d0.js")
    digest = hashlib.sha256(legacy_script.encode("utf-8")).hexdigest()
    assert digest == "240856d04e854a40d3a50436700e0e1c8b4b1aec6dcd7a65657c03cb808055b1"
    assert digest in explainer_document.GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256
    document = _relation_document()
    legacy_html = document["html"].replace(
        GENERIC_EXECUTABLE_SCRIPT, legacy_script, 1
    )
    assert legacy_html != document["html"]
    legacy_document = {**document, "html": legacy_html}
    explainer_document.validate_explainer_document(legacy_document)
    assert explainer_projection.project_known_script(legacy_html) == legacy_html
    wired = explainer_projection.wire_document({"document": legacy_document})
    assert wired["complexity"] == "interactive"
    assert wired["html"] == legacy_html
    forged_html = document["html"].replace(
        GENERIC_EXECUTABLE_SCRIPT, legacy_script + "\n// forged", 1
    )
    with pytest.raises(ValueError, match="固定可信脚本"):
        explainer_document.validate_interactive_html(forged_html)
    assert explainer_projection.project_known_script(forged_html) == ""


@pytest.mark.parametrize(
    "fixture",
    ["generic_script_9ba9acaf.js", "generic_script_240856d0.js"],
)
@pytest.mark.parametrize(
    "raw",
    [
        PROCESS_MODES_MODEL_RESPONSE,
        SUPPLY_DEMAND_MODEL_RESPONSE,
        TRACE_ARRAY_MODEL_RESPONSE,
        VECTOR_MODEL_RESPONSE,
    ],
)
def test_legacy_script_refuses_extended_generic_data(fixture: str, raw: str) -> None:
    payload = parse_generic_response(raw)
    document = build_generic_document(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        summary_markdown=payload["summaryMarkdown"],
        scene=payload["scene"],
    )
    legacy_script = _legacy_fixture(fixture)
    legacy_html = document["html"].replace(
        GENERIC_EXECUTABLE_SCRIPT, legacy_script, 1
    )
    assert legacy_html != document["html"]
    with pytest.raises(ValueError, match="旧脚本"):
        explainer_document.validate_explainer_document(
            {**document, "html": legacy_html}
        )
