# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pyyaml==6.0.5",
# ]
# ///
"""Unit tests for sandbox.py. Run with: uv run tests/test_sandbox.py"""

import contextlib
import io
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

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


class SecretFileTests(unittest.TestCase):
    def test_find_secret_files_matches_in_subfolders(self):
        files = [".env", "config/.env", "deploy/.env.production", "certs/server.pem",
                 "a/b/tls.key", "x.pfx", "y.p12", "home/id_rsa", "home/id_rsa.pub",
                 "src/app.py"]
        self.assertEqual(sandbox.find_secret_files(files), files[:-1])

    def test_find_secret_files_ignores_case(self):
        files = [".ENV", "Server.PEM", "home/ID_RSA", "Deploy/.Env.Production"]
        self.assertEqual(sandbox.find_secret_files(files), files)

    def test_find_secret_files_ignores_lookalikes(self):
        self.assertEqual(
            sandbox.find_secret_files(
                ["environment.py", ".envrc", "keys.md", "monkey.pyc", "docs/pem.txt"]),
            [])


class MainTests(unittest.TestCase):
    def test_main_unknown_repo_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sandbox.yaml"
            p.write_text("repos:\n  app:\n    path: /x\n", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = sandbox.main(["--config", str(p), "pull", "other"])
        self.assertEqual(code, 1)
        self.assertIn("app", err.getvalue())
        self.assertIn("other", err.getvalue())


class BundleTests(unittest.TestCase):
    def test_copied_bundle_removes_container_file_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = sandbox.RepoConfig("app", Path(tmp), "main")
            with patch.object(sandbox, "run"), patch.object(sandbox, "pi_exec") as pe:
                with self.assertRaises(RuntimeError):
                    with sandbox.copied_bundle(repo, "main") as path:
                        self.assertEqual(path, "/tmp/sandbox-app.bundle")
                        raise RuntimeError("clone failed")
        pe.assert_called_with(["rm", "-f", "/tmp/sandbox-app.bundle"], check=False)


class PullHelperTests(unittest.TestCase):
    def test_patch_path(self):
        p = sandbox.patch_path("app", datetime(2026, 12, 15, 9, 5, 7))
        self.assertEqual(p, sandbox.SCRIPT_DIR / "patches" / "app-20261215-090507.patch")

    def test_apply_command(self):
        repo, patch_file = Path("C:/src/My App"), Path("C:/p/x.patch")
        self.assertEqual(sandbox.apply_command(repo, patch_file, False),
                         ["git", "-C", "C:/src/My App", "apply", "C:/p/x.patch"])
        self.assertEqual(sandbox.apply_command(repo, patch_file, True),
                         ["git", "-C", "C:/src/My App", "apply", "--ignore-whitespace",
                          "C:/p/x.patch"])

    def test_display_command_works_in_powershell_and_git_bash(self):
        # Forward slashes and single quotes: no backslash loss in Git Bash,
        # no $ expansion in PowerShell.
        cmd = sandbox.apply_command(Path("C:/src/My $App"), Path("C:/p/x.patch"), False)
        self.assertEqual(sandbox.display_command(cmd),
                         "git -C 'C:/src/My $App' apply 'C:/p/x.patch'")


class BranchWarningTests(unittest.TestCase):
    def git(self, repo: Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c",
                        "user.email=t@localhost", *args], check=True, capture_output=True)

    def test_branch_warning_when_other_branch_checked_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_path = Path(tmp) / "r"
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo_path)], check=True)
            self.git(repo_path, "commit", "-q", "--allow-empty", "-m", "one")
            self.git(repo_path, "switch", "-q", "-c", "feature")
            repo = sandbox.RepoConfig("r", repo_path, "main")
            warning = sandbox.branch_warning(repo, "main")
            self.assertIsNotNone(warning)
            self.assertIn("feature", warning)
            self.assertIsNone(sandbox.branch_warning(repo, "feature"))


class CleanTextTests(unittest.TestCase):
    def test_clean_text_removes_terminal_control_characters(self):
        text = sandbox.clean_text("ok\x1b[2K\rfake\x07 line\n\tnext\x9b")
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\r", text)
        self.assertNotIn("\x07", text)
        self.assertNotIn("\x9b", text)
        self.assertIn("\n\tnext", text)


if __name__ == "__main__":
    unittest.main()
