"""Architecture Gate rule G9: only the transport module may touch the Tauri API.

The desktop shell talks to Rust through one module (``lib/desktop-api.ts``), which
owns the ``isTauri`` guard and the dynamic ``@tauri-apps/api/core`` import. A page
or component that imports the Tauri package, or reaches the ``__TAURI__`` global
itself, bypasses that guard: it breaks in browser/dev mode and makes the transport
boundary impossible to audit. The rule is a static text scan - it never imports,
executes or builds the frontend.

Allowlist: ``lib/desktop-api.ts`` and every ``*.d.ts`` (ambient declarations).

Known coverage limits - this gate only stops the common direct connections and
does NOT replace the architecture review:

* module names assembled at runtime (``import('@tauri-apps/' + 'api/core')``,
  ``import(someVariable)``) are invisible;
* an ``as string`` cast or a variable holding the specifier still passes only
  because the literal is written out; a computed specifier does not;
* reaching the global through an alias (``const g = window; g.__TAURI__``,
  ``const key = '__TAURI__'; window[key]``) is invisible;
* other Tauri entry points (plugins, ``@tauri-apps/api/*`` re-exports wrapped in
  a local helper) are only caught when the package name is written literally;
* comments are stripped before matching, so a comment cannot fail the gate, but a
  string literal that merely mentions the package name still does.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.architecture_gate_support import Violation, assert_no_unexpected, load_baseline

RULE = "G9"
ALLOWED_FILES = frozenset({"lib/desktop-api.ts"})
SCANNED_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"})

# A quoted specifier covers static imports, re-exports, require() and dynamic
# import(); the closing quote keeps it from matching prose without quotes.
_TAURI_SPECIFIER = re.compile(r"""['"`]@tauri-apps/api(?:/[\w./-]+)?['"`]""")
# window.__TAURI__ / globalThis.__TAURI__ plus the bracket form.
_TAURI_GLOBAL = re.compile(
    r"""\b(?:window|globalThis)\s*(?:\.\s*__TAURI__|\[\s*['"`]__TAURI__['"`]\s*\])"""
)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT = re.compile(r"//[^\n]*")


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


def frontend_src_root() -> Path:
    """``frontend/src`` of the repository this test file lives in."""
    return Path(__file__).resolve().parents[2] / "frontend" / "src"


def _blank(match: re.Match[str]) -> str:
    """Replace a comment with spaces so line numbers stay stable."""
    return "".join("\n" if char == "\n" else " " for char in match.group(0))


def _strip_comments(text: str) -> str:
    return _LINE_COMMENT.sub(_blank, _BLOCK_COMMENT.sub(_blank, text))


def _violation(relative: str, line: int, detail: str) -> Violation:
    return Violation(
        rule=RULE,
        key=f"{relative}:{line}",
        path=relative,
        line=line,
        detail=f"{relative}:{line} {detail}",
    )


def _file_violations(path: Path, src_root: Path) -> list[Violation]:
    """Violations in one file, ignoring the allowlist."""
    relative = path.relative_to(src_root).as_posix()
    violations = []
    for lineno, line in enumerate(_strip_comments(path.read_text(encoding="utf-8")).splitlines(), 1):
        if _TAURI_SPECIFIER.search(line):
            violations.append(_violation(relative, lineno, "imports the Tauri API package"))
        elif _TAURI_GLOBAL.search(line):
            violations.append(_violation(relative, lineno, "reaches the Tauri global directly"))
    return violations


def _is_allowed(relative: str) -> bool:
    return relative in ALLOWED_FILES or relative.endswith(".d.ts")


def detect_tauri_direct_access(src_root: Path) -> list[Violation]:
    """Tauri imports / global access outside the allowlisted transport files."""
    violations: list[Violation] = []
    for path in sorted(src_root.rglob("*")):
        if not path.is_file() or path.suffix not in SCANNED_SUFFIXES:
            continue
        relative = path.relative_to(src_root).as_posix()
        if _is_allowed(relative):
            continue
        violations.extend(_file_violations(path, src_root))
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_real_repository_reaches_tauri_only_through_the_transport() -> None:
    violations = detect_tauri_direct_access(frontend_src_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


def test_detector_sees_the_transport_it_allowlists() -> None:
    """Anti-vacuous guard: the transport file WOULD be a violation."""
    src_root = frontend_src_root()
    transport = src_root / "lib" / "desktop-api.ts"

    violations = _file_violations(transport, src_root)

    assert violations, "the transport must contain the Tauri import the rule looks for"
    assert "@tauri-apps/api" in violations[0].detail or "Tauri" in violations[0].detail
    assert detect_tauri_direct_access(src_root) == []


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _src_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "frontend"
    src_root = root / "src"
    for relative, source in files.items():
        target = src_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return src_root


def test_g9_detects_a_static_tauri_import(tmp_path: Path) -> None:
    src_root = _src_tree(
        tmp_path,
        {
            "pages/X.tsx": (
                "import { invoke } from \"@tauri-apps/api/core\"\n"
                "\n"
                "export function start() {\n"
                "  return invoke('start_backend')\n"
                "}\n"
            )
        },
    )

    violations = detect_tauri_direct_access(src_root)

    assert [violation.key for violation in violations] == ["pages/X.tsx:1"]
    assert violations[0].rule == RULE
    assert violations[0].path == "pages/X.tsx"
    assert violations[0].detail.endswith("imports the Tauri API package")


def test_g9_detects_direct_global_access(tmp_path: Path) -> None:
    src_root = _src_tree(
        tmp_path,
        {
            "pages/Y.tsx": (
                "export async function stop() {\n"
                "  return window.__TAURI__.invoke('stop_backend')\n"
                "}\n"
            )
        },
    )

    violations = detect_tauri_direct_access(src_root)

    assert [violation.key for violation in violations] == ["pages/Y.tsx:2"]
    assert violations[0].detail.endswith("reaches the Tauri global directly")


def test_g9_detects_global_aliases_and_bracket_access(tmp_path: Path) -> None:
    src_root = _src_tree(
        tmp_path,
        {
            "lib/direct.ts": "export const a = globalThis.__TAURI__.invoke\n",
            "lib/bracket.ts": "export const b = globalThis['__TAURI__'].invoke\n",
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(src_root)]

    assert keys == ["lib/bracket.ts:1", "lib/direct.ts:1"]


def test_g9_detects_single_quotes_multiline_and_dynamic_import(tmp_path: Path) -> None:
    src_root = _src_tree(
        tmp_path,
        {
            # Multi-line static import, single-quoted specifier.
            "pages/MultiLine.tsx": (
                "import {\n"
                "  invoke,\n"
                "} from '@tauri-apps/api/core'\n"
            ),
            # Dynamic import inside a helper, double quotes.
            "lib/dynamic.ts": (
                "export async function call(cmd: string) {\n"
                "  const { invoke } = await import(\"@tauri-apps/api/core\")\n"
                "  return invoke(cmd)\n"
                "}\n"
            ),
            # CommonJS require and a re-export both count as connections.
            "lib/require.cjs": "const core = require('@tauri-apps/api/core')\n",
            "lib/reexport.ts": "export * from '@tauri-apps/api/event'\n",
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(src_root)]

    assert keys == [
        "lib/dynamic.ts:2",
        "lib/reexport.ts:1",
        "lib/require.cjs:1",
        "pages/MultiLine.tsx:3",
    ]


def test_g9_allows_the_transport_and_ambient_declarations(tmp_path: Path) -> None:
    src_root = _src_tree(
        tmp_path,
        {
            "lib/desktop-api.ts": (
                "async function invoke<T>(cmd: string): Promise<T> {\n"
                "  const { invoke: tauriInvoke } = await import('@tauri-apps/api/core' as string)\n"
                "  return tauriInvoke(cmd)\n"
                "}\n"
            ),
            "vite-env.d.ts": (
                "interface Window {\n"
                "  __TAURI__?: { invoke: (cmd: string) => Promise<unknown> }\n"
                "}\n"
                "declare const globalThisSpan: typeof globalThis.__TAURI__\n"
            ),
            "pages/Types.d.ts": "export declare const tauri: typeof window.__TAURI__\n",
        },
    )

    assert detect_tauri_direct_access(src_root) == []
    # The transport would be a violation without the allowlist.
    assert _file_violations(src_root / "lib" / "desktop-api.ts", src_root)


def test_g9_ignores_capability_checks_and_comments(tmp_path: Path) -> None:
    """The existing pattern only probes for the global; it never reaches it."""
    src_root = _src_tree(
        tmp_path,
        {
            "routes/index.tsx": (
                "const isTauri = typeof window !== 'undefined' && '__TAURI__' in window\n"
                "\n"
                "// never import @tauri-apps/api/core here\n"
                "/* window.__TAURI__.invoke('x') is what the transport hides */\n"
                "export const routes = isTauri ? ['/desktop'] : []\n"
            )
        },
    )

    assert detect_tauri_direct_access(src_root) == []


def test_g9_ratchet_rejects_a_baseline_that_misses_a_site(tmp_path: Path) -> None:
    src_root = _src_tree(
        tmp_path, {"pages/Z.tsx": "import { invoke } from '@tauri-apps/api/core'\n"}
    )
    violations = detect_tauri_direct_access(src_root)

    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(RULE, violations, {RULE: {}})
