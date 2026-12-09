"""Offline fixture verification: no Go build, provider, GUI, or real credentials."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verification_build import EXES, prepare


class VerificationBuildTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.stage = self.repo / "stage"
        self.stage.mkdir()
        self.ui = self.repo / "frontend/src/page.ts"
        self.ui.parent.mkdir(parents=True)
        self.ui.write_text("current")
        self.dist = self.repo / "frontend/dist/index.html"
        self.dist.parent.mkdir()
        self.dist.write_text("preexisting stale bundle")
        self.calls = 0
        clean = patch.dict(os.environ, {"PATH": os.environ["PATH"]}, clear=True)
        clean.start()
        self.addCleanup(clean.stop)

    def build(self, repo):
        self.calls += 1
        self.dist.write_text(self.ui.read_text())
        for name in EXES:
            (repo / "desktop/build" / name).write_text(name)

    def run_build(self, reuse=False):
        return prepare(self.repo, self.stage, reuse, self.build)

    def test_existing_dist_rebuilt_and_verified_hot_reuse(self):
        with self.assertRaisesRegex(ValueError, "no reusable"):
            self.run_build(True)
        proof = self.run_build()
        self.assertEqual((self.stage / "dist/index.html").read_text(), "current")
        self.assertEqual(self.run_build(True), proof)
        self.assertEqual(self.calls, 1)

    def test_dirty_source_new_go_file_and_manual_artifact_edits(self):
        self.run_build()
        for path in [self.ui, self.repo / "desktop/new.go", self.dist,
                     self.repo / "desktop/build" / EXES[1]]:
            with self.subTest(path=path):
                previous = path.read_bytes() if path.exists() else None
                path.write_text("different")
                with self.assertRaisesRegex(ValueError, "rerun without"):
                    self.run_build(True)
                if previous is not None:
                    path.write_bytes(previous)
                else:
                    path.unlink()
        self.assertEqual(self.calls, 1)

    def test_staged_extra_file_rejected(self):
        self.run_build()
        (self.stage / "dist/unexpected.js").write_text("another generation")
        with self.assertRaisesRegex(ValueError, "staged artifact"):
            self.run_build(True)

    def test_failed_rebuild_and_custom_dotenv_cannot_be_reused(self):
        self.run_build()
        def broken(_):
            raise RuntimeError("build failed")

        with self.assertRaises(RuntimeError):
            prepare(self.repo, self.stage, False, broken)
        with self.assertRaisesRegex(ValueError, "no reusable"):
            self.run_build(True)
        (self.repo / "frontend/.env.local").touch()
        self.run_build()
        (self.repo / "frontend/.env.local").unlink()
        with self.assertRaisesRegex(ValueError, "no reusable"):
            self.run_build(True)


if __name__ == "__main__":
    unittest.main()
