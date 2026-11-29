"""The single owner of "which parent variables a DSH child inherits".

Every DSH child process is started with an **explicit** environment, never with
``{**os.environ, **run_env}``: a credential in the parent must not reach the
child by accident. That rule leaves a second question - *which* variables are
allowed to survive - and that question has exactly one answer, here.

Why it needs an owner: the list was written out at each call site by hand, so it
drifted. The POSIX list came out empty, which is not a leak but a **broken
child**: an ``npm``-shaped ``dsh`` launcher is a ``#!/usr/bin/env node`` script
that needs ``PATH`` to find its interpreter, and an interpreter that links a
shared ``libpython`` found only through ``LD_LIBRARY_PATH`` cannot be loaded at
all. Both failures surface the same way - the invoking shell reports exit status
127 - which reads like a missing binary instead of a missing variable.

The list is deliberately small and shaped by what the child's own loader needs:

POSIX
    ``PATH``            the launcher may be an ``env``-shebang script, and the
                        runtime spawns further children by name.
    ``LD_LIBRARY_PATH`` the interpreter the launcher resolves may be a build
                        whose shared library is found only through it (the shape
                        of the ``setup-python`` toolchain). Without it ``exec``
                        fails with ``ENOENT`` and the shell reports 127.
    ``HOME``            Node's ``os.homedir()``, Python's ``expanduser`` and any
                        agent-spawned MCP child resolve user-level config and
                        cache roots through it. Passing it keeps the child
                        agreeing with the parent about what the user's home is;
                        dropping it makes the child fall back to the password
                        entry, which is a *different* home whenever the parent
                        overrides ``HOME`` (containers, sandboxes, test
                        harnesses). It stays a directory name only: run state
                        lives in the run-owned ``DSH_HOME``, and no credential
                        travels this way.
Windows
    ``PATH``            same reason as POSIX.
    ``SystemRoot`` / ``SYSTEMROOT``
                        the interpreter and Winsock load from
                        ``%SystemRoot%\\System32``; a child without it does not
                        start. Both spellings are kept because the parent may
                        carry either.
    ``TEMP`` / ``TMP``  the interpreter and the ``npm``/MCP children it starts
                        need a writable temp directory.

Nothing else is inherited. Provider keys, credentials, launch-configuration
variables and product settings reach the child only through the explicit run
environment, which is owned by :mod:`app.services.agent.dsh_launch`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Final

#: Parent variables a child inherits per platform, in the order they are applied.
#: A variable that is unset (or set to the empty string) is *omitted*: an empty
#: value is not the same thing as "not configured", and passing ``PATH=""``
#: would disable the search path instead of leaving it alone.
INHERITED_VARIABLES: Final[Mapping[str, tuple[str, ...]]] = {
    "posix": ("PATH", "LD_LIBRARY_PATH", "HOME"),
    "nt": ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP"),
}


def inherited_names(
    *, platform: str | None = None, environ: Mapping[str, str] | None = None
) -> tuple[str, ...]:
    """The inherited variable names this environment actually carries."""

    source = os.environ if environ is None else environ
    names = INHERITED_VARIABLES[platform or os.name]
    return tuple(name for name in names if source.get(name))


def child_environment(
    extra: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The complete child environment: inherited platform variables, then ``extra``.

    ``extra`` is the run-owned half - ``DSH_HOME``, telemetry flags, the per-run
    credential variable, test-fixture switches - and always wins, so a caller can
    pin a value on purpose. ``platform``/``environ`` exist so the rule can be
    checked for the other platform without pretending to run there; production
    calls it with no arguments.
    """

    source = os.environ if environ is None else environ
    environment = {
        name: source[name]
        for name in inherited_names(platform=platform, environ=source)
    }
    if extra:
        environment.update(extra)
    return environment


__all__ = ["INHERITED_VARIABLES", "child_environment", "inherited_names"]
