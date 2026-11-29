"""Launch material for one DSH run: home, patches, environment, routing, cleanup.

A run's launch has three parties: the adapter that wants a run, the DSH child
that needs a private home and a patch set, and the credential preparation that
owns a per-run directory. This module is where that material is assembled and
handed over with an explicit owner, so the failure path of ``start`` and the
settle path of a live session run the *same* cleanup protocol instead of two
hand-written copies.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def remove_runtime_home(path: Path) -> None:
    """Remove one run's home, tolerating the handles Windows still holds."""

    # Windows can briefly retain directory handles after the launcher exits.
    for delay in (0, 0.05, 0.1, 0.2, 0.4):
        if delay:
            time.sleep(delay)
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            if not path.exists():
                return
        except OSError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32, 145}:
                break
    logger.warning("could not remove DSH runtime home %s", path.name)


__all__ = ["remove_runtime_home"]
