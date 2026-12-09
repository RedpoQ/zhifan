"""Architecture Gate rule G9: no Tauri package may be reached anywhere in the repo.

The desktop shell moved from Tauri (Rust) to the Go host (`desktop/`, MyGo). The
frontend reaches it through one module — ``frontend/src/lib/desktop-api.ts`` — which
owns the desktop-mode guard and is being switched to ``./desktop-client`` (the
generated MyGo binding) in the step after this gate. A page, a component, a build
config or a helper script that imports the Tauri package, concatenates its name at
runtime, or reaches the ``__TAURI__`` global itself bypasses that seam: it breaks in
browser/dev mode, keeps a retired dependency alive, and makes the transport
boundary impossible to audit.

The rule is a static text scan - it never imports, executes or builds the frontend.
Scope is the whole repository's *code* (``.ts/.tsx/.js/.jsx/.mjs/.cjs``), not only
``frontend/src``: the Tauri package could also be reached from ``vite.config.ts``,
``frontend/index.html``'s module scripts, or a script under ``scripts/``. Markdown is
out of scope: migration prose cites the retired package by name on purpose.

Allowlist: none. The seam switched to ``./desktop-client`` (the generated MyGo
binding) in #655, so ``frontend/src/lib/desktop-api.ts`` is scanned like any other
file and a Tauri reference there fails too. Ambient ``*.d.ts`` declarations are
scanned as well: the ``__TAURI__`` global no longer exists, so nothing needs to
declare it.

Dependency declarations are checked too: no ``@tauri-apps/*`` package may appear
in ``frontend/package.json`` or its lock, and the ``tauri`` script is gone.

Known coverage limits - this gate only stops the common direct connections and
does NOT replace the architecture review:

* a specifier assembled entirely from pieces (``const p = '@tauri'; p + '-apps'``)
  is invisible; a literal prefix (``import('@tauri-apps/' + x)``) is caught;
* an indirection that renames the package through data (a JSON file loaded at
  runtime) is invisible;
* reaching the global through an alias (``const g = window; g.__TAURI__``,
  ``const key = '__TAURI__'; window[key]``) is invisible;
* other Tauri entry points wrapped in a local helper are only caught when the
  package name is written literally;
* comments are stripped before matching, so a comment cannot fail the gate, but a
  string literal that merely mentions the package name still does.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.architecture_gate_support import Violation, assert_no_unexpected, load_baseline

RULE = "G9"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCANNED_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"})
#: Directories that are not repository code: installs, build output, tool state.
SKIPPED_DIRECTORIES = frozenset(
    {
        ".git",
        ".logs",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "target",
    }
)
#: Paths that are tooling for the retired WebDriver channel (contract C12), not the
#: app's code surface: the browser-automation drivers probe `window.__TAURI__` to
#: decide whether they are in a shell. `docs/DESKTOP_VERIFICATION.md` and those
#: drivers belong to the desktop-verification slice (M7), so a hit here would block
#: this gate on work another slice owns rather than on a real seam violation.
SKIPPED_PREFIXES = ("frontend/scripts/", ".claude/")

# A quoted literal that *begins* with the package name covers static imports,
# re-exports, require(), dynamic import(), and runtime concatenation: the literal
# in `import('@tauri-apps/' + 'api/core')` is `'@tauri-apps/'`, which this matches.
# The closing quote is deliberately not required, for the same reason.
_TAURI_SPECIFIER = re.compile(r"""['"`]@tauri-apps/""")
# window.__TAURI__ / globalThis.__TAURI__ plus the bracket form.
_TAURI_GLOBAL = re.compile(
    r"""\b(?:window|globalThis)\s*(?:\.\s*__TAURI__|\[\s*['"`]__TAURI__['"`]\s*\])"""
)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT = re.compile(r"//[^\n]*")


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


def repository_root() -> Path:
    """Root of the repository this test file lives in."""
    return REPOSITORY_ROOT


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


def _file_violations(path: Path, root: Path) -> list[Violation]:
    """Violations in one file, ignoring the allowlist."""
    relative = path.relative_to(root).as_posix()
    violations = []
    for lineno, line in enumerate(_strip_comments(path.read_text(encoding="utf-8")).splitlines(), 1):
        if _TAURI_SPECIFIER.search(line):
            violations.append(_violation(relative, lineno, "references the Tauri API package"))
        elif _TAURI_GLOBAL.search(line):
            violations.append(_violation(relative, lineno, "reaches the Tauri global directly"))
    return violations


def _scanned_files(root: Path):
    for path in sorted(root.rglob("*")):
        if path.suffix not in SCANNED_SUFFIXES or not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if SKIPPED_DIRECTORIES.intersection(Path(relative).parts[:-1]):
            continue
        if relative.startswith(SKIPPED_PREFIXES):
            continue
        yield path


def detect_tauri_direct_access(root: Path) -> list[Violation]:
    """Tauri package / global access anywhere in the repository's code."""
    violations: list[Violation] = []
    for path in _scanned_files(root):
        violations.extend(_file_violations(path, root))
    return sorted(violations, key=lambda item: (item.path, item.line))


# ---------------------------------------------------------------------------
# Gate tests against the real repository
# ---------------------------------------------------------------------------


def test_real_repository_has_no_tauri_reference() -> None:
    violations = detect_tauri_direct_access(repository_root())

    assert load_baseline()[RULE] == {}
    assert_no_unexpected(RULE, violations, load_baseline())
    assert violations == []


def test_the_declared_tauri_packages_are_gone() -> None:
    """A dependency is a code reference too: the retired host leaves no declaration."""
    root = repository_root()
    manifest = json.loads((root / "frontend" / "package.json").read_text(encoding="utf-8"))

    declared = {
        name
        for group in (
            "dependencies",
            "devDependencies",
            "optionalDependencies",
            "peerDependencies",
        )
        for name in manifest.get(group, {})
        if name.startswith("@tauri-apps")
    }

    assert declared == set()
    assert "tauri" not in manifest.get("scripts", {})
    # The lock is a declaration too: `npm install` must not bring one back either.
    lock = (root / "frontend" / "package-lock.json").read_text(encoding="utf-8")
    assert "@tauri-apps" not in lock


def test_the_switched_seam_is_no_longer_an_exception(tmp_path: Path) -> None:
    """#655 dropped the named exception: the seam path is scanned like any other file."""
    root = repository_root()
    seam = root / "frontend" / "src" / "lib" / "desktop-api.ts"

    assert _file_violations(seam, root) == []
    assert detect_tauri_direct_access(root) == []

    # The path itself is not exempt: the same repository path in a synthetic tree fails.
    synthetic = _repo_tree(
        tmp_path,
        {"frontend/src/lib/desktop-api.ts": "import { invoke } from '@tauri-apps/api/core'\n"},
    )

    assert [violation.key for violation in detect_tauri_direct_access(synthetic)] == [
        "frontend/src/lib/desktop-api.ts:1"
    ]


# ---------------------------------------------------------------------------
# Synthetic trees: negative tests (a gate without one is not a gate)
# ---------------------------------------------------------------------------


def _repo_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    for relative, source in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8", newline="\n")
    return root


def test_g9_detects_a_static_tauri_import_outside_the_seam(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/pages/X.tsx": (
                "import { invoke } from \"@tauri-apps/api/core\"\n"
                "\n"
                "export function start() {\n"
                "  return invoke('start_backend')\n"
                "}\n"
            )
        },
    )

    violations = detect_tauri_direct_access(root)

    assert [violation.key for violation in violations] == ["frontend/src/pages/X.tsx:1"]
    assert violations[0].rule == RULE
    assert violations[0].path == "frontend/src/pages/X.tsx"
    assert violations[0].detail.endswith("references the Tauri API package")


def test_g9_detects_a_runtime_concatenated_specifier(tmp_path: Path) -> None:
    """The point of the widened pattern: the package name is written in pieces."""
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/lib/loader.ts": (
                "export async function load(module: string) {\n"
                "  return import('@tauri-apps/' + module)\n"
                "}\n"
            ),
            "frontend/src/lib/template.ts": (
                "export async function load(module: string) {\n"
                "  return import(`@tauri-apps/api/${module}`)\n"
                "}\n"
            ),
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(root)]

    assert keys == ["frontend/src/lib/loader.ts:2", "frontend/src/lib/template.ts:2"]


def test_g9_detects_the_package_outside_frontend_src(tmp_path: Path) -> None:
    """The old scope was `frontend/src`; a build config is code as well."""
    root = _repo_tree(
        tmp_path,
        {
            "frontend/vite.config.ts": (
                "import { plugin } from '@tauri-apps/api/core'\n"
                "export default { plugins: [plugin()] }\n"
            ),
            "scripts/launch.mjs": "import '@tauri-apps/plugin-shell'\n",
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(root)]

    assert keys == ["frontend/vite.config.ts:1", "scripts/launch.mjs:1"]


def test_g9_detects_direct_global_access(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/pages/Y.tsx": (
                "export async function stop() {\n"
                "  return window.__TAURI__.invoke('stop_backend')\n"
                "}\n"
            )
        },
    )

    violations = detect_tauri_direct_access(root)

    assert [violation.key for violation in violations] == ["frontend/src/pages/Y.tsx:2"]
    assert violations[0].detail.endswith("reaches the Tauri global directly")


def test_g9_detects_global_aliases_and_bracket_access(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/lib/direct.ts": "export const a = globalThis.__TAURI__.invoke\n",
            "frontend/src/lib/bracket.ts": "export const b = globalThis['__TAURI__'].invoke\n",
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(root)]

    assert keys == ["frontend/src/lib/bracket.ts:1", "frontend/src/lib/direct.ts:1"]


def test_g9_detects_single_quotes_multiline_and_dynamic_import(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {
            # Multi-line static import, single-quoted specifier.
            "frontend/src/pages/MultiLine.tsx": (
                "import {\n"
                "  invoke,\n"
                "} from '@tauri-apps/api/core'\n"
            ),
            # Dynamic import inside a helper, double quotes.
            "frontend/src/lib/dynamic.ts": (
                "export async function call(cmd: string) {\n"
                "  const { invoke } = await import(\"@tauri-apps/api/core\")\n"
                "  return invoke(cmd)\n"
                "}\n"
            ),
            # CommonJS require and a re-export both count as connections.
            "frontend/src/lib/require.cjs": "const core = require('@tauri-apps/api/core')\n",
            "frontend/src/lib/reexport.ts": "export * from '@tauri-apps/api/event'\n",
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(root)]

    assert keys == [
        "frontend/src/lib/dynamic.ts:2",
        "frontend/src/lib/reexport.ts:1",
        "frontend/src/lib/require.cjs:1",
        "frontend/src/pages/MultiLine.tsx:3",
    ]


def test_g9_scans_ambient_declarations_and_the_seam(tmp_path: Path) -> None:
    """No file is exempt any more — not the seam, not a ``*.d.ts`` declaration."""
    root = _repo_tree(
        tmp_path,
        {
            "frontend/src/lib/desktop-api.ts": "export const call = window.__TAURI__.invoke\n",
            "frontend/src/vite-env.d.ts": "declare const seam: typeof globalThis.__TAURI__\n",
        },
    )

    keys = [violation.key for violation in detect_tauri_direct_access(root)]

    assert keys == ["frontend/src/lib/desktop-api.ts:1", "frontend/src/vite-env.d.ts:1"]


def test_g9_ignores_markdown_comments_and_dependency_free_capability_checks(
    tmp_path: Path,
) -> None:
    """Prose and a `'__TAURI__' in window` capability probe are not connections."""
    root = _repo_tree(
        tmp_path,
        {
            "docs/MYGO_HOST_CONTRACT.md": (
                "| `@tauri-apps/*` dependency | `frontend/package.json` |\n"
            ),
            "frontend/src/routes/index.tsx": (
                "const isMyGo = typeof window !== 'undefined' && '__TAURI__' in window\n"
                "\n"
                "// never import @tauri-apps/api/core here\n"
                "/* window.__TAURI__.invoke('x') is what the seam hides */\n"
                "export const routes = isMyGo ? ['/desktop'] : []\n"
            ),
        },
    )

    assert detect_tauri_direct_access(root) == []


def test_g9_skips_installs_and_build_output(tmp_path: Path) -> None:
    """`node_modules` holds the package on purpose; it is not repository code."""
    root = _repo_tree(
        tmp_path,
        {
            "frontend/node_modules/@tauri-apps/api/core.js": "export const invoke = 1\n",
            "frontend/dist/assets/index.js": "import '@tauri-apps/api/core'\n",
            "frontend/src/lib/clean.ts": "export const value = 1\n",
        },
    )

    assert detect_tauri_direct_access(root) == []


def test_g9_ratchet_rejects_a_baseline_that_misses_a_site(tmp_path: Path) -> None:
    root = _repo_tree(
        tmp_path,
        {"frontend/src/pages/Z.tsx": "import { invoke } from '@tauri-apps/api/core'\n"},
    )
    violations = detect_tauri_direct_access(root)

    with pytest.raises(AssertionError, match="new violations"):
        assert_no_unexpected(RULE, violations, {RULE: {}})
