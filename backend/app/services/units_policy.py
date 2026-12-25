"""The single owner of the ``units.on_demand`` switch.

Import only produces readable material (``documents`` / ``pages`` / ``chunks``).
Teaching organization (``learning_units`` rows, i.e. TeachingGroups) is produced
by an explicit action, and reading never writes (``docs/PRODUCT_CHARTER.md``,
Issue #287).

The switch is the answer a client reads to decide whether it may organize on its
own. ``True`` means the client shows the explicit entry and waits; ``False``
means the client may ask for organization immediately and open the first chapter.
Either way the write goes through the explicit organization request - no import
or reprocess path reads this value, so ``False`` cannot bring back "organize on
import" (Issue #414). It is deliberately the smallest form of the value: one
process environment variable, read in one place. There is no settings table, no
config-file migration and no per-document override - those would create a second
source of truth for a value that only needs to answer "may the client organize
without being asked?".

Frontend readers get the same value through ``GET /api/units-policy``; they must
not read the environment themselves, so both sides cannot diverge.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

#: Environment variable that carries the switch. Absolute name so a caller
#: cannot accidentally rely on a shorter alias.
UNITS_ON_DEMAND_ENV = "ZHIFAN_UNITS_ON_DEMAND"

#: Default when the variable is absent. Flipped to ``True`` in P4 (Issue #287),
#: after docs + full backend + full frontend (unit and integration) + the Tauri
#: gate passed at the merged head. Import produces readable material; teaching
#: organization is an explicit action. ``ZHIFAN_UNITS_ON_DEMAND=0`` tells the
#: client it may organize immediately instead of showing the explicit entry; it
#: does not re-enable organization inside import (Issue #414).
DEFAULT_ON_DEMAND = True

_TRUTHY = frozenset({"1", "true", "on", "yes"})
_FALSY = frozenset({"0", "false", "off", "no"})


def on_demand(environ: Mapping[str, str] | None = None) -> bool:
    """Whether teaching organization is an explicit, on-demand action.

    Unset, blank and unrecognized values fall back to :data:`DEFAULT_ON_DEMAND`
    rather than raising: a typo must not take the import path down, and the
    answer it falls back to is the documented default. An empty value is not a
    way to say "off" - ``0`` is.
    """

    source = os.environ if environ is None else environ
    raw = (source.get(UNITS_ON_DEMAND_ENV) or "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    return DEFAULT_ON_DEMAND
