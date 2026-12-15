# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pyyaml==6.0.5",
# ]
# ///
"""Unit tests for sandbox.py. Run with: uv run tests/test_sandbox.py"""

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sandbox  # noqa: E402


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, text: str) -> Path:
        p = self.tmp / "sandbox.yaml"
        p.write_text(textwrap.dedent(text), encoding="utf-8")
        return p

    def test_load_config_reads_repos(self):
        app = (self.tmp / "app").as_posix()
        lib = (self.tmp / "lib").as_posix()
        p = self.write(f"""
            repos:
              app:
                path: "{app}"
                branch: main
              lib:
                path: "{lib}"
            """)
        cfg = sandbox.load_config(p)
        self.assertEqual(cfg["app"], sandbox.RepoConfig("app", Path(app), "main"))
        self.assertEqual(cfg["lib"].path, Path(lib))
        self.assertIsNone(cfg["lib"].branch)

    def test_load_config_expands_home_and_keeps_spaces(self):
        p = self.write("""
            repos:
              app:
                path: "~/My Repos/app"
            """)
        cfg = sandbox.load_config(p)
        self.assertEqual(cfg["app"].path, Path.home() / "My Repos" / "app")

    def test_load_config_rejects_bad_names(self):
        for bad in ["../x", "a b", "x;rm", "", ".", ".."]:
            with self.subTest(name=bad):
                p = self.write(f"""
                    repos:
                      "{bad}":
                        path: /x
                    """)
                with self.assertRaises(sandbox.ToolError):
                    sandbox.load_config(p)

    def test_load_config_rejects_unknown_keys(self):
        p = self.write("""
            repos:
              app:
                path: /x
                brnach: main
            """)
        with self.assertRaisesRegex(sandbox.ToolError, "brnach"):
            sandbox.load_config(p)
        p = self.write("""
            repo:
              app:
                path: /x
            """)
        with self.assertRaisesRegex(sandbox.ToolError, "repo"):
            sandbox.load_config(p)

    def test_load_config_requires_path(self):
        p = self.write("""
            repos:
              app:
                branch: main
            """)
        with self.assertRaises(sandbox.ToolError):
            sandbox.load_config(p)

    def test_load_config_missing_file(self):
        with self.assertRaisesRegex(sandbox.ToolError, "sandbox.example.yaml"):
            sandbox.load_config(self.tmp / "nope.yaml")


if __name__ == "__main__":
    unittest.main()
