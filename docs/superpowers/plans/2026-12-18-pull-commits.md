# `pull --commits` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `pull --commits`, which saves Pi's commits since `sandbox-base` as one mbox file to apply with `git am`.

**Architecture:** `cmd_pull` gets a `commits` flag. With the flag, it refuses uncommitted work, writes `git format-patch --stdout sandbox-base..HEAD` to `patches/<name>-<ts>.mbox`, and checks the combined diff `sandbox-base..HEAD` with the existing `git apply --check` logic. That logic moves into one helper that both modes share.

**Tech Stack:** Python 3.10+, stdlib `unittest` with `unittest.mock`, git, docker compose. Run with `uv run`.

**Spec:** `docs/superpowers/specs/2026-12-18-pull-commits-design.md`

## Global Constraints

- The default `pull` behaviour and output stay unchanged.
- Never apply anything to the host repository.
- All text from the container is printed through `info()` (which calls `clean_text`).
- No new dependencies.
- Commit only when the user asks (user's CLAUDE.md). The commit steps below are checkpoints to offer, not to run unprompted.

## Review Focus

1. Untracked files only (no modified files) in the container with `--commits` → stop. `git status --porcelain` lists them, so the existing check covers this. Test: `test_pull_commits_stops_on_uncommitted_changes` uses `?? new.txt`.
2. `--commits` with zero commits but no dirty files → "No commits ... No file written." Write no file. Test: `test_pull_commits_no_commits`.
3. Default `pull` still calls `git add -A`, and `--commits` must not. Staging would hide nothing, but it changes the container state. Test: assert no `add` call in the `--commits` tests.
4. Commit subjects with terminal escape characters → cleaned. They go through `info()`, so no new test is needed.
5. CRLF host → the printed command includes `--ignore-whitespace` for `am` too. Test: `test_apply_command_am`.

---

### Task 1: `pull --commits`

**Files:**
- Modify: `sandbox.py`
- Test: `tests/test_sandbox.py`
- Modify: `README.md` (section 4.5: the commands table, the options table, and the usual order)

**Interfaces:**
- `patch_path(name: str, now: datetime, suffix: str = ".patch") -> Path`
- `apply_command(repo_path: Path, patch: Path, ignore_whitespace: bool, am: bool = False) -> list[str]`. With `am=True`, the git subcommand is `am`.
- `cmd_pull(repo: RepoConfig, *, commits: bool = False) -> None`
- The parser: `pull` gets `--commits` (`store_true`). `main` passes `commits=args.commits`.

- [ ] **Step 1: Write the failing tests** in `tests/test_sandbox.py`

```python
def test_patch_path_mbox(self):
    p = sandbox.patch_path("app", datetime(2026, 12, 15, 9, 5, 7), ".mbox")
    self.assertEqual(p, sandbox.SCRIPT_DIR / "patches" / "app-20261215-090507.mbox")

def test_apply_command_am(self):
    self.assertEqual(sandbox.apply_command(Path("C:/r"), Path("C:/p/x.mbox"), True, am=True),
                     ["git", "-C", "C:/r", "am", "--ignore-whitespace", "C:/p/x.mbox"])

def test_parser_pull_commits(self):
    self.assertTrue(sandbox.build_parser().parse_args(["pull", "x", "--commits"]).commits)
    self.assertFalse(sandbox.build_parser().parse_args(["pull", "x"]).commits)
```

There are also two `cmd_pull` tests. Patch `resolve_branch` (it returns `"main"`), `require_container_dir` (it returns `"/workspace/app"`), and `pi_exec`. `pi_exec` returns `CompletedProcess(args, 0, stdout=...)` keyed on `args[1]`: `status`, `rev-list`, `format-patch`, `add`.
- `test_pull_commits_stops_on_uncommitted_changes`: `status` → `b"?? new.txt\n"`. Expect `ToolError` whose message contains `"uncommitted"`. No `format-patch` or `add` call.
- `test_pull_commits_no_commits`: `status` → `b""`, `rev-list --count` → `b"0\n"`. Expect output containing `"No commits"`. No `format-patch` or `add` call. Patch `patch_path` to a temp dir and assert that no file exists there.

- [ ] **Step 2: Run them and check that they fail.** Run: `uv run tests/test_sandbox.py`. Expected: the 5 new tests fail or error. The old tests pass.

- [ ] **Step 3: Implement in `sandbox.py`**

- Add `suffix` to `patch_path` and `am` to `apply_command`.
- Move the shared second half of `cmd_pull` (the branch warning, `apply --stat`, `apply --check` with the `--ignore-whitespace` retry, and the base/head warning) into `report_apply_check(repo, branch, dest, diff_file: Path) -> bool`, which returns `ignore_ws`. Keep the existing messages. In them, say "the work" instead of "the patch" only where the text is shared. The default-mode output stays the same.
- In `--commits` mode:
  1. Read `git status --porcelain`. If it isn't empty, raise `ToolError`: there are uncommitted changes in `dest`, so have Pi commit them, or use `pull` without `--commits`.
  2. Count the commits with `git rev-list --count sandbox-base..HEAD`. If the count is 0, print `No commits in {dest} since sandbox-base. No file written.` and return.
  3. Write `git format-patch --stdout --binary sandbox-base..HEAD` to `patch_path(name, now, ".mbox")`.
  4. Print the subjects (`git log --reverse --format=%s sandbox-base..HEAD`) with a header, for example `N commit(s):`.
  5. For the check, write `git diff --binary sandbox-base HEAD` to a temp file (`tempfile.TemporaryDirectory`) and pass it to `report_apply_check`.
  6. Print `apply_command(..., am=True)`, and then `If a commit does not apply: git -C <repo> am --abort`.
- Default mode: as now. `git add -A` and `diff --cached` go to a `.patch` file, then `report_apply_check(path)`, and the apply command is printed.
- Update the `pull` parser help: `save Pi's work as a patch file (never applied)`. Add `--commits` help: `save Pi's commits as an mbox file for 'git am' (needs no uncommitted changes)`.

- [ ] **Step 4: Run the tests.** Run: `uv run tests/test_sandbox.py`. Expected: all tests pass.

- [ ] **Step 5: README.** In the commands table, add a row for `uv run sandbox.py pull myrepo --commits`. In the options table, add `pull --commits`. In "The usual order", add a note to step 3/4: with `--commits`, apply with `git am`, and the commits keep Pi's messages and author.

- [ ] **Step 6: Manual check (if the container is running).** Push a test repo, make two commits in the container, run `pull --commits`, then `git am` on the host. Check that the host has the two commits. Also check that one uncommitted file makes it stop.

- [ ] **Step 7: Commit (only when the user asks).** `git add -- sandbox.py tests/test_sandbox.py README.md docs/superpowers/specs/2026-12-18-pull-commits-design.md docs/superpowers/plans/2026-12-18-pull-commits.md`
