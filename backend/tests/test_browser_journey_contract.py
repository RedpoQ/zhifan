"""Exercise the same browser verdicts as the live journey without starting services."""

import subprocess
from pathlib import Path


def test_browser_journey_contract() -> None:
    root = Path(__file__).resolve().parents[2]
    library = root / ".claude/skills/verify/scripts/lib"
    suites = sorted(library.glob("*.test.mjs"))
    assert library / "journey.test.mjs" in suites
    subprocess.run(["node", "--test", *suites], cwd=root, check=True, timeout=60)
