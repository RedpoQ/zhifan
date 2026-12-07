"""The isolation guard must fail on a real difference, not only look reassuring.

``backend/tests/conftest.py`` asserts at session end that the repository
``data/`` root and the real per-user config root did not move. A guard that
cannot fail is not a guard, and a session-scoped fixture is awkward to test from
the outside, so this file tests the two observable halves:

* ``tests.isolation_fingerprint`` distinguishes unchanged, added, removed and
  rewritten files, and ``assert_unchanged`` raises with a printable diff
  (negative tests, driven on a synthetic directory);
* inside a live session the fixture really redirected the config root, the data
  root, and the home directory a subprocess would resolve
  (``test_I9``-style assertions on the fixture's own effects).

Mutation check: delete the ``HOME``/``USERPROFILE`` assignment or the config
root fingerprint from ``conftest.py`` and the tests below fail by name.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services import config_dir
from app.storage import database
from tests.isolation_fingerprint import assert_unchanged, diff, fingerprint


def test_fingerprint_is_stable_for_an_unchanged_tree(tmp_path: Path) -> None:
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "zhifan.sqlite3").write_bytes(b"db")
    before = fingerprint(tmp_path)
    assert before == fingerprint(tmp_path)
    assert diff(before, before) == "  (no structural difference)"
    assert_unchanged(before, fingerprint(tmp_path), tmp_path, "synthetic root")


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda root: (root / "agent-providers").mkdir(), "+ dir  agent-providers"),
        (
            lambda root: (
                (root / "agent-providers").mkdir(exist_ok=True),
                (root / "agent-providers" / "p1.json").write_text("{}"),
            ),
            "+ file agent-providers/p1.json",
        ),
        (lambda root: (root / "index" / "zhifan.sqlite3").unlink(), "- file index/zhifan.sqlite3"),
        # Same size, different bytes: only the sha256 catches this.
        (lambda root: (root / "index" / "zhifan.sqlite3").write_bytes(b"DB"), "~ file index/zhifan.sqlite3"),
    ],
    ids=["new-directory", "new-file", "removed-file", "rewritten-same-size"],
)
def test_assert_unchanged_fails_on_every_kind_of_write(tmp_path, mutate, expected) -> None:
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "zhifan.sqlite3").write_bytes(b"db")
    before = fingerprint(tmp_path)
    mutate(tmp_path)
    after = fingerprint(tmp_path)
    assert after != before, "the mutation did not change the fingerprint"
    assert expected in diff(before, after)
    with pytest.raises(AssertionError, match=r"TEST DATA ISOLATION VIOLATION"):
        assert_unchanged(before, after, tmp_path, "synthetic root")


def test_assert_unchanged_names_the_root_and_refuses_to_clean_up(tmp_path: Path) -> None:
    before = fingerprint(tmp_path)
    (tmp_path / "leak.json").write_text("{\"secret\": \"redacted\"}")
    with pytest.raises(AssertionError) as caught:
        assert_unchanged(before, fingerprint(tmp_path), tmp_path, "per-user config (~/.zhifan)")
    message = str(caught.value)
    assert "per-user config (~/.zhifan)" in message
    assert "leak.json" in message
    assert "do NOT clean them up yourself" in message


# --- live-session effects of the fixture ----------------------------------


def test_I9_config_root_is_redirected_under_the_isolated_data_root() -> None:
    data_root = database.get_default_data_dir().resolve()
    assert config_dir.CONFIG_DIR.resolve().is_relative_to(data_root), (
        "I9: config_dir.CONFIG_DIR is not isolated under the session data root; "
        "a credential write would land in the developer's real ~/.zhifan"
    )
    assert config_dir.config_file().resolve().is_relative_to(data_root), (
        "I9: config_dir.config_file() is not isolated under the session data root"
    )


def test_I10_subprocess_home_resolves_the_isolated_config_root() -> None:
    for name in ("HOME", "USERPROFILE"):
        value = os.environ.get(name)
        assert value, f"I10: {name} was not pointed at an isolated home"
        home = Path(value).resolve()
        assert home.is_relative_to(database.get_default_data_dir().resolve()), (
            f"I10: {name}={value} is outside the session data root; a subprocess "
            "booting the app would resolve the real ~/.zhifan"
        )
        assert config_dir.CONFIG_DIRNAME not in os.listdir(home), (
            "I10: the isolated home already contains a real .zhifan directory"
        )


def test_I11_desktop_config_service_no_longer_holds_a_frozen_path() -> None:
    from app.services import desktop_config_service

    assert not hasattr(desktop_config_service, "CONFIG_FILE"), (
        "I11: desktop_config_service still binds CONFIG_FILE by value; isolating "
        "config_dir.CONFIG_DIR cannot reach it"
    )
    assert not hasattr(desktop_config_service, "CONFIG_DIR"), (
        "I11: desktop_config_service still binds CONFIG_DIR by value"
    )
    assert config_dir.config_file().resolve().is_relative_to(
        database.get_default_data_dir().resolve()
    ), "I11: config_file() does not follow the isolated config root"
    source = Path(desktop_config_service.__file__).read_text(encoding="utf-8")
    assert "CONFIG_DIR" not in source.replace("config_dir.CONFIG_DIR", ""), (
        "I11: desktop_config_service still mentions a bare CONFIG_DIR; read it "
        "through the config_dir module at call time"
    )


def test_I12_baselines_are_taken_before_collection(test_data_isolation) -> None:
    """The snapshot must exist at conftest import, not when the fixture runs.

    pytest imports a conftest before it collects test modules, so a module that
    writes the real user data while being imported lands between "conftest
    loaded" and "fixture started". A snapshot taken inside the fixture would miss
    exactly that window. Identity, not equality: ``fingerprint()`` builds a new
    tuple on every call, so ``is`` distinguishes "reused the import-time
    snapshot" from "took another one later".
    """
    import tests.conftest as conftest_module

    assert test_data_isolation.baseline is conftest_module._DATA_BASELINE, (
        "the repository data/ baseline was not the one taken at conftest import"
    )
    assert test_data_isolation.real_config_root == conftest_module._REAL_CONFIG_ROOT, (
        "the config baseline root does not match the one resolved at conftest import"
    )
