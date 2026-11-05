"""Filesystem boundary checks also runnable with stdlib unittest, without ASGI."""

import tempfile
import unittest
from pathlib import Path

from app.static_paths import resolve_frontend_path


class FrontendPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.root = self.directory / "dist"
        self.root.mkdir()
        (self.root / "index.html").write_text("bundled index", encoding="utf-8", newline="\n")
        self.sentinel = self.directory / "outside.txt"
        self.sentinel.write_text("outside sentinel", encoding="utf-8", newline="\n")

    def test_normal_and_nested_resources(self):
        nested = self.root / "icons"
        nested.mkdir()
        (nested / "logo.svg").write_text("bundled icon", encoding="utf-8", newline="\n")
        self.assertEqual(resolve_frontend_path(self.root, "icons/logo.svg").read_text(encoding="utf-8"), "bundled icon")
        self.assertEqual(resolve_frontend_path(self.root, "icons/../index.html").read_text(encoding="utf-8"), "bundled index")

    def test_parent_and_absolute_paths_cannot_read_sentinel(self):
        for requested in ("../outside.txt", "x/../../outside.txt", str(self.sentinel)):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                resolve_frontend_path(self.root, requested)

    def test_windows_syntax_and_null_are_rejected_on_all_platforms(self):
        for requested in ("..\\outside.txt", "C:outside.txt", "C:/outside.txt", "\\\\server\\share", "bad\x00name"):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                resolve_frontend_path(self.root, requested)

    def test_directory_prefix_is_not_membership(self):
        sibling = self.directory / "dist-other"
        sibling.mkdir()
        (sibling / "file.txt").write_text("outside sibling", encoding="utf-8", newline="\n")
        with self.assertRaises(ValueError):
            resolve_frontend_path(self.root, "../dist-other/file.txt")

    def test_external_symlink_is_rejected(self):
        try:
            (self.root / "escape.txt").symlink_to(self.sentinel)
        except (OSError, NotImplementedError):
            self.skipTest("Platform cannot create symlinks in the test directory")
        with self.assertRaises(ValueError):
            resolve_frontend_path(self.root, "escape.txt")

    def test_internal_symlink_remains_usable(self):
        try:
            (self.root / "entry.html").symlink_to(self.root / "index.html")
        except (OSError, NotImplementedError):
            self.skipTest("Platform cannot create symlinks in the test directory")
        self.assertEqual(resolve_frontend_path(self.root, "entry.html").read_text(encoding="utf-8"), "bundled index")

    def test_url_escapes_are_not_decoded_twice(self):
        candidate = resolve_frontend_path(self.root, "%2e%2e%2foutside.txt")
        self.assertEqual(candidate.parent, self.root)
        self.assertFalse(candidate.exists())
