"""Tests for the project version metadata."""

from __future__ import annotations

import contextlib
import io
import re
import unittest
from pathlib import Path

import cbxy_editor
import chika_cbxy

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class VersionTest(unittest.TestCase):
    def test_version_is_semver(self) -> None:
        self.assertRegex(chika_cbxy.__version__, SEMVER)

    def test_pyproject_version_matches_module_version(self) -> None:
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        self.assertIsNotNone(match)
        self.assertEqual(chika_cbxy.__version__, match.group(1))

    def test_editor_uses_the_same_version(self) -> None:
        self.assertEqual(chika_cbxy.__version__, cbxy_editor.__version__)
        app = cbxy_editor.EditorApp(None, None, model_path=None)
        try:
            self.assertEqual(chika_cbxy.__version__, app.session_payload()["version"])
        finally:
            app.close()

    def test_cli_version_flag(self) -> None:
        for module in (chika_cbxy, cbxy_editor):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), self.assertRaises(
                SystemExit
            ) as context:
                module.parse_args(["--version"])
            self.assertEqual(0, context.exception.code)
            self.assertIn(module.__version__, output.getvalue())


if __name__ == "__main__":
    unittest.main()
