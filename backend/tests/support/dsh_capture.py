"""Read what the DSH stdio fixture captured at launch and at ``session/prompt``.

The fixture (``tests/fixtures/fake_dsh_runtime.py``) writes JSONL when
``STUB_DSH_PROMPT_LOG`` is set, one record per event:

* ``{"method": "launch/patches", "patches": [{"path": ..., "text": ...}]}``
  — the **actual bytes** of every ``--patch`` file at launch time;
* ``{"method": "session/prompt", "params": {...}}`` — the user-turn content.

Both are needed to check the two layers separately: the trusted overlay
(``personaPrefix``) and the untrusted user turn. This module only parses; it
never writes, launches or imports the product.
"""

from __future__ import annotations

import json
from pathlib import Path


def _records(log: str | Path) -> list[dict]:
    path = Path(log)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def prompt_frames(log: str | Path) -> list[dict]:
    """Every ``session/prompt`` params object, in launch order."""

    return [record["params"] for record in _records(log)
            if record.get("method") == "session/prompt"]


def prompt_texts(log: str | Path) -> list[str]:
    return [block["text"] for params in prompt_frames(log)
            for block in params.get("contentBlocks", []) if block.get("type") == "text"]


def patch_snapshots(log: str | Path) -> list[list[dict]]:
    """One list of ``{"path", "text"}`` per launch (the patch layer per process)."""

    return [record["patches"] for record in _records(log)
            if record.get("method") == "launch/patches"]


def persona_overlay_texts(log: str | Path) -> list[str]:
    """The ``personaPrefix`` payload of every patch that declares that module.

    A per-run overlay and the static startup persona both land here; the caller
    decides which one it is looking at by comparing against the product's static
    patch text.
    """

    overlays: list[str] = []
    for snapshot in patch_snapshots(log):
        for patch in snapshot:
            text = patch.get("text") or ""
            if "personaPrefix: |-" not in text:
                continue
            lines = text.splitlines()
            start = lines.index("    personaPrefix: |-")
            body = []
            for line in lines[start + 1:]:
                if not line.startswith("      "):
                    break
                body.append(line[6:])
            overlays.append("\n".join(body))
    return overlays


__all__ = [
    "patch_snapshots", "persona_overlay_texts", "prompt_frames", "prompt_texts",
]
