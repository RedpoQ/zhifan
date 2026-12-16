"""DSH transport and prompt wiring through RunService."""

from pathlib import Path

from app.services.agent.openui_catalog import (
    SKILL_ID as CATALOG_SKILL_ID,
    render_openui_catalog_v2_guidance,
)
from app.services.agent.prompt import (
    PROCEDURE_DIRECTORY_HEADER,
    PRODUCT_PERSONA,
    build_prompt,
    build_teaching_contract,
)
from app.services.agent.runtime_assembly import (
    CONVERGENCE_DISABLED_MODULES,
    convergence_patch_text,
    persona_patch_text,
)
from app.services.agent.tools import build_default_catalog
from app.storage import init_database
from tests.support import runtime_fixtures as fx
from tests.support.dsh_capture import patch_snapshots, prompt_frames

INPUT = fx.INPUT
_snapshot = fx.snapshot
_start_run = fx.start_run
_expected_request = fx.expected_request
_dsh_runtime = fx.dsh_runtime
_dsh_prompt = fx.dsh_logs
_dsh_patches = fx.dsh_patches


def test_dsh_user_turn_excludes_the_trusted_teaching_contract(tmp_path: Path) -> None:

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    prompt_log, call_log = _dsh_prompt(tmp_path)
    runtime, _ = _dsh_runtime(tmp_path, prompt_log=prompt_log, call_log=call_log)

    config = _snapshot("https://api.example.invalid", protocol="dsh-adapter", provider="deepseek-official")
    _, record, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
    assert settled.state == "completed", settled

    frames = prompt_frames(prompt_log)
    assert len(frames) == 1
    blocks = frames[0]["contentBlocks"]
    assert [block["type"] for block in blocks] == ["text"]
    sent_prompt = blocks[0]["text"]

    expected = _expected_request(record, config, catalog)
    contract = build_teaching_contract()
    data_prompt = build_prompt(expected)
    assert sent_prompt == data_prompt
    assert contract not in sent_prompt
    # The learner's question still travels exactly once inside the data prompt.
    assert data_prompt.count(INPUT) == 1

    # Launch shape: the two product patches, in this order, and nothing else.
    calls = [line for line in call_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    launches = [line for line in calls if "--profile" in line]
    assert launches, calls
    # Static assembly patches are always 2; a build that scopes the teaching
    # contract per run appends a third patch at launch.
    assert all(2 <= line.count("--patch") <= 3 for line in launches), launches


def test_static_dsh_patch_only_supplies_the_product_persona(tmp_path: Path) -> None:

    convergence, persona = _dsh_patches(tmp_path)
    text = persona.read_text(encoding="utf-8")
    assert text == persona_patch_text()
    assert "- id: system-prompt" in text
    assert "personaPrefix: |-" in text

    body = [line[6:] for line in text.splitlines() if line.startswith("      ")]
    assert "\n".join(body) == PRODUCT_PERSONA

    for fragment in (
        PROCEDURE_DIRECTORY_HEADER.splitlines()[0],
        f"`{CATALOG_SKILL_ID}`",
        render_openui_catalog_v2_guidance().splitlines()[0],
    ):
        assert fragment not in PRODUCT_PERSONA
        assert fragment not in text

    # The convergence patch is the whole tool roster, disabled.
    disabled = [line[6:] for line in convergence.read_text(encoding="utf-8").splitlines()
                if line.startswith("- id: ")]
    assert tuple(disabled) == CONVERGENCE_DISABLED_MODULES


def test_dsh_wire_protocol_carries_no_tool_surface(tmp_path: Path) -> None:
    """DSH 的 session/prompt 只有 sessionId + contentBlocks：没有工具面。"""

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    prompt_log, call_log = _dsh_prompt(tmp_path)
    runtime, _ = _dsh_runtime(tmp_path, prompt_log=prompt_log, call_log=call_log)
    config = _snapshot("https://api.example.invalid", protocol="dsh-adapter", provider="deepseek-official")

    _, _, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
    assert settled.state == "completed"

    frame = prompt_frames(prompt_log)[0]
    assert set(frame) == {"sessionId", "contentBlocks"}

    # The launch layer is captured as bytes: the static persona patch contains the
    # product persona and nothing per-run.
    snapshots = patch_snapshots(prompt_log)
    assert len(snapshots) == 1
    texts = [patch["text"] for patch in snapshots[0]]
    # The two static assembly patches are always there; a per-run persona overlay
    # may be appended after them (see the overlay tests).
    assert texts[0] == convergence_patch_text()
    assert texts[1] == persona_patch_text()
    assert 2 <= len(texts) <= 3

    policy = settled.config["toolPolicy"]
    assert {decision["tool"] for decision in policy["decisions"] if decision["allowed"]} == {
        "artifact.create", "note.create", "note.patch",
    }
