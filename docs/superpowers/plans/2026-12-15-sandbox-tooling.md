# Sandbox Tooling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `sandbox.py` tool, run with `uv run`, that pushes a host repository into the running `pi` container, updates it with new host commits, and pulls Pi's work out as a reviewable patch, configured by a local `sandbox.yaml`.

**Architecture:** One Python script with PEP 723 inline metadata and a uv lock file. It calls `git` and `docker compose` with argument lists (no shell), with the working directory set to the script folder for `docker compose`. Pure logic (configuration, secret-file names, patch names, apply command) has stdlib `unittest` tests. Docker flows are checked manually against the real container, as the spec requires.

**Tech Stack:** Python >= 3.10, PyYAML (pinned), uv 0.13.15 (host), git, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-15-sandbox-tooling-design.md`

## Global Constraints

- No admin rights. No machine-wide installs. uv is installed in user scope (authorized 2026-12-15).
- Package sources: public PyPI and GitHub Python builds are permitted. No other new dependencies.
- No shell pipelines and no `shell=True`. Every external command is an argument list to `subprocess.run`.
- Patch bytes are never decoded or re-encoded. Read and write as bytes.
- The tool never writes in the host repository, never applies, stages, checks out, or commits there. Only `git bundle create` (to a temp dir outside the repository), `git ls-tree`, `git status`, `git rev-parse`, `git apply --stat`, and `git apply --check` run against it.
- The container `.git` folder is never copied to the host. Only patch bytes from stdout come out.
- No change to `allowlist.txt`, `compose.yaml`, or the Dockerfiles.
- The tool does not print file contents or the token.
- Work on branch `feature/sandbox-tooling`. Commit messages end with `Co-Authored-By: Claude <noreply@anthropic.com>`. Stage files by path only.
- The test runner is stdlib `unittest` (part of Python, not a new framework). Run tests with `uv run tests/test_sandbox.py`.

## Review Focus

1. **A host path with spaces or a Windows drive letter** (`C:/Users/me/My Repos/x`, `~/src/x`): `push` must work. Test: `test_load_config_expands_home_and_keeps_spaces` in Task 1.
2. **A repository name that is a path or shell text** (`../x`, `a b`, `x;rm`): the configuration must reject it before any command runs. Test: `test_load_config_rejects_bad_names` in Task 1.
3. **A secret file in a subfolder** (`config/.env`, `certs/server.pem`, `deploy/.env.production`): the check must match on the base name, not only the root. Test: `test_find_secret_files_matches_in_subfolders` in Task 2.
4. **A file whose name only looks similar** (`environment.py`, `.envrc`, `keys.md`, `monkey.pyc`): must not stop `push`. Test: `test_find_secret_files_ignores_lookalikes` in Task 2.
5. **A failure in the middle of `push` or `update`** (copy fails, clone fails): no bundle is left on the host or in the container. Test: `test_copied_bundle_removes_container_file_on_error` in Task 3. `update` uses the same `copied_bundle`.

---

### Task 1: Setup, configuration loading, and the test harness

**Files:**
- Create: `sandbox.py`
- Create: `sandbox.py.lock`
- Create: `sandbox.example.yaml`
- Create: `tests/test_sandbox.py`
- Modify: `.gitignore`

**Interfaces:**
- Produces:
  - `SCRIPT_DIR: Path` (folder of `sandbox.py`)
  - `class ToolError(Exception)`: any error shown to the user; `main` prints `str(e)` and returns 1.
  - `@dataclass(frozen=True) class RepoConfig: name: str; path: Path; branch: str | None`
  - `load_config(path: Path) -> dict[str, RepoConfig]`: raises `ToolError` on any problem.

- [ ] **Step 1: Create branch and install uv**

```powershell
git switch -c feature/sandbox-tooling
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/0.13.15/install.ps1 | iex"
```

Open a new terminal (the installer changes the user PATH), then run `uv --version`.
Expected: `uv 0.13.15 ...`

- [ ] **Step 2: Create `sandbox.py` with the inline metadata**

Header:

```python
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml==<X>"]
# ///
```

Get `<X>` with `uv add --script sandbox.py pyyaml`, then change the specifier to `==` the version it chose. Then `uv lock --script sandbox.py` to create `sandbox.py.lock`.

- [ ] **Step 3: Write the failing tests in `tests/test_sandbox.py`**

The test file has the same PEP 723 header as `sandbox.py`, adds the repository root to `sys.path`, imports `sandbox`, and ends with `unittest.main()`. Each test writes YAML to a `tempfile.TemporaryDirectory()`.

```python
def test_load_config_reads_repos(self):
    # repos: {app: {path: <tmp>/app, branch: main}, lib: {path: <tmp>/lib}}
    cfg = sandbox.load_config(p)
    self.assertEqual(cfg["app"], sandbox.RepoConfig("app", Path(tmp, "app"), "main"))
    self.assertIsNone(cfg["lib"].branch)

def test_load_config_expands_home_and_keeps_spaces(self):
    # repos: {app: {path: "~/My Repos/app"}}
    self.assertEqual(cfg["app"].path, Path.home() / "My Repos" / "app")

def test_load_config_rejects_bad_names(self):
    for bad in ["../x", "a b", "x;rm", ""]:
        with self.assertRaises(sandbox.ToolError): ...

def test_load_config_rejects_unknown_keys(self):
    # repos: {app: {path: x, brnach: main}}  -> ToolError mentioning "brnach"
    # top level {repo: {...}}                 -> ToolError mentioning "repo"

def test_load_config_requires_path(self):
    # repos: {app: {branch: main}} -> ToolError

def test_load_config_missing_file(self):
    # path that does not exist -> ToolError whose message names sandbox.example.yaml
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `uv run tests/test_sandbox.py`
Expected: FAIL (`AttributeError: module 'sandbox' has no attribute 'load_config'`)

- [ ] **Step 5: Implement `ToolError`, `RepoConfig`, `load_config(path: Path) -> dict[str, RepoConfig]`**

Use `yaml.safe_load`. Name pattern `^[A-Za-z0-9._-]+$`, and reject `.` and `..`. Allowed keys: top level `repos`; per repository `path`, `branch`. `path` goes through `Path(os.path.expanduser(...))`. Do not check here that the path exists; `push` does that.

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run tests/test_sandbox.py`
Expected: PASS, 6 tests

- [ ] **Step 7: Create `sandbox.example.yaml` and update `.gitignore`**

`sandbox.example.yaml`: the schema from the spec section "Configuration", with comments, and one example repository with a placeholder path.

Add to `.gitignore`:

```text
sandbox.yaml
patches/
```

- [ ] **Step 8: Commit**

```powershell
git add -- sandbox.py sandbox.py.lock sandbox.example.yaml tests/test_sandbox.py .gitignore
git commit -m "feat: sandbox tool configuration loading"
```

---

### Task 2: Command runner, container access, secret-file check, and CLI

**Files:**
- Modify: `sandbox.py`
- Modify: `tests/test_sandbox.py`

**Interfaces:**
- Consumes: `ToolError`, `RepoConfig`, `load_config` (Task 1).
- Produces:
  - `run(cmd: list[str], *, cwd: Path | None = None, input: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess[bytes]`: captures stdout and stderr as bytes. If `check` and the exit code is not 0, raises `ToolError` with the command and decoded stderr (`errors="replace"`). If the program is not found, raises `ToolError` that names it.
  - `pi_exec(args: list[str], *, workdir: str | None = None, input: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess[bytes]`: runs `docker compose exec -T [-w workdir] pi <args>` with `cwd=SCRIPT_DIR`.
  - `ensure_pi_running() -> None`: `docker compose ps --status running --services` in `SCRIPT_DIR`; `ToolError` with `docker compose up -d` as the fix if `pi` is not listed.
  - `container_dir(repo: RepoConfig) -> str`: returns `f"/workspace/{repo.name}"`.
  - `container_dir_exists(repo: RepoConfig) -> bool`: `pi_exec(["test", "-d", ...], check=False).returncode == 0`.
  - `resolve_branch(repo: RepoConfig) -> str`: `repo.branch` or the host's current branch (`git -C <path> symbolic-ref --short HEAD`). `ToolError` if the path is not a git repository, or the branch has no commit (`git rev-parse --verify <branch>^{commit}`).
  - `find_secret_files(paths: list[str]) -> list[str]`: the paths whose base name matches `SECRET_PATTERNS = [".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*"]` (`fnmatch.fnmatchcase` on `PurePosixPath(p).name`).
  - `main(argv: list[str] | None = None) -> int`: argparse with `--config` (default `SCRIPT_DIR / "sandbox.yaml"`) and subcommands `push NAME [--replace] [--allow-secret-files]`, `update NAME [--discard]`, `pull NAME`. Loads the configuration, finds the name (`ToolError` listing the known names if absent), calls `ensure_pi_running()`, then the `cmd_*` function. Catches `ToolError`: prints to stderr, returns 1. The script ends with `if __name__ == "__main__": sys.exit(main())`.
  - In this task, `cmd_push`, `cmd_update`, and `cmd_pull` raise `ToolError("not implemented")`.

- [ ] **Step 1: Write the failing tests**

```python
def test_find_secret_files_matches_in_subfolders(self):
    files = [".env", "config/.env", "deploy/.env.production", "certs/server.pem",
             "a/b/tls.key", "x.pfx", "y.p12", "home/id_rsa", "home/id_rsa.pub", "src/app.py"]
    self.assertEqual(sandbox.find_secret_files(files), files[:-1])

def test_find_secret_files_ignores_lookalikes(self):
    self.assertEqual(sandbox.find_secret_files(
        ["environment.py", ".envrc", "keys.md", "monkey.pyc", "docs/pem.txt"]), [])

def test_main_unknown_repo_name(self):
    # config with repo "app"; main(["--config", p, "pull", "other"]) returns 1
    # and stderr (captured with contextlib.redirect_stderr) contains "app"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run tests/test_sandbox.py`
Expected: FAIL, 3 new tests (`find_secret_files` and `main` are missing)

- [ ] **Step 3: Implement the interfaces listed above**

`test_main_unknown_repo_name` must fail on the name before `ensure_pi_running()`, so that the test does not need Docker.

Note: `fnmatch` with `.env.*` does not match `.envrc`, and `*.key` does not match `keys.md`. Check that the two tests from step 1 pin this.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run tests/test_sandbox.py`
Expected: PASS, 9 tests

- [ ] **Step 5: Manual check of the Docker part**

With the stack running: `uv run sandbox.py pull app` with a valid configuration.
Expected: `not implemented`, exit code 1.
Then `docker compose stop pi` and the same command.
Expected: a message that `pi` is not running, with `docker compose up -d`. Then `docker compose start pi`, and send the token again (README section 3).

- [ ] **Step 6: Commit**

```powershell
git add -- sandbox.py tests/test_sandbox.py
git commit -m "feat: sandbox tool runner, secret-file check, and CLI"
```

---

### Task 3: `push`

**Files:**
- Modify: `sandbox.py`

**Interfaces:**
- Consumes: everything from Task 2.
- Produces:
  - `copied_bundle(repo: RepoConfig, branch: str) -> ContextManager[str]`: a `contextlib.contextmanager`. It makes `git bundle create <tmpdir>/sandbox-<name>.bundle <branch>` in a `tempfile.TemporaryDirectory()`, runs `docker compose cp <host file> pi:/tmp/sandbox-<name>.bundle`, and yields the container path. In `finally`, it runs `pi_exec(["rm", "-f", <container path>], check=False)`. The temp dir removes the host file.
  - `cmd_push(repo: RepoConfig, *, replace: bool, allow_secret_files: bool) -> None`

- [ ] **Step 1: Write the failing cleanup test (Review Focus 5)**

Uses `unittest.mock.patch.object` on `sandbox.run` and `sandbox.pi_exec`; no Docker.

```python
def test_copied_bundle_removes_container_file_on_error(self):
    repo = sandbox.RepoConfig("app", Path(tmp), "main")
    with patch.object(sandbox, "run"), patch.object(sandbox, "pi_exec") as pe:
        with self.assertRaises(RuntimeError):
            with sandbox.copied_bundle(repo, "main") as path:
                self.assertEqual(path, "/tmp/sandbox-app.bundle")
                raise RuntimeError("clone failed")
    pe.assert_called_with(["rm", "-f", "/tmp/sandbox-app.bundle"], check=False)
```

Run: `uv run tests/test_sandbox.py`
Expected: FAIL (`copied_bundle` is missing)

- [ ] **Step 2: Implement `copied_bundle` and `cmd_push`**

Follow spec `push` steps 1 to 8 in order. Details:
- Step 1 warning: `git -C <path> status --porcelain` not empty → print "Uncommitted changes in <path> are not copied."
- Step 2: `git -C <path> ls-tree -r --name-only <branch>`, decode as UTF-8, split lines, `find_secret_files`. Error text lists the files and names `--allow-secret-files`.
- Step 3 with `--replace`: `pi_exec(["rm", "-rf", container_dir(repo)])`.
- Step 6: `pi_exec(["git", "clone", "--branch", branch, bundle, dir])`, then `pi_exec(["git", "remote", "remove", "origin"], workdir=dir)`, then `pi_exec(["git", "tag", "sandbox-base"], workdir=dir)`.
- Step 8 prints: `docker compose exec -w /workspace/<name> pi pi --model foundry/YOUR-DEPLOYMENT-NAME`, and a reminder to send the token (README section 3).

Run: `uv run tests/test_sandbox.py`
Expected: PASS, 10 tests

- [ ] **Step 3: Make a throwaway test repository**

```powershell
$t = "$env:TEMP\sbx-test"; git init $t; Set-Content $t\a.txt "one"; git -C $t add a.txt; git -C $t commit -m one; Set-Content $t\b.txt "two"; git -C $t add b.txt; git -C $t commit -m two
```

Add `sbx-test: {path: <that path>}` to `sandbox.yaml`.

- [ ] **Step 4: Verify spec checks 1 and 2**

Run: `uv run sandbox.py push sbx-test`
Then: `docker compose exec -w /workspace/sbx-test pi sh -c 'ls -la; git log --oneline; git tag; git remote -v'`
Expected: `a.txt` and `b.txt` owned by `node`, 2 commits, tag `sandbox-base`, no remote.
Run `push sbx-test` again: error naming `--replace`. Run with `--replace`: succeeds.

- [ ] **Step 5: Verify spec check 3**

`git init` an empty repository, add it as `sbx-empty`, `push sbx-empty`.
Expected: clear error about no commits, exit code 1, nothing created in the container.

- [ ] **Step 6: Verify spec check 4**

Commit `config/.env` in `sbx-test`. `push sbx-test --replace`: stops and lists `config/.env`. With `--allow-secret-files` too: succeeds. Remove the commit afterwards (`git -C $t reset --hard HEAD~1`; this is the throwaway repository only).

- [ ] **Step 7: Check that no bundle is left after real runs**

After steps 4 to 6: `docker compose exec pi ls /tmp` shows no `sandbox-*.bundle`, and `%TEMP%` has no leftover temp folder with a bundle. (The failure path is covered by the test in step 1.)

- [ ] **Step 8: Commit**

```powershell
git add -- sandbox.py tests/test_sandbox.py
git commit -m "feat: sandbox push command"
```

---

### Task 4: `pull`

**Files:**
- Modify: `sandbox.py`
- Modify: `tests/test_sandbox.py`

**Interfaces:**
- Consumes: Task 2 and Task 3 (`container_dir`, `pi_exec`, `resolve_branch`).
- Produces:
  - `patch_path(name: str, now: datetime) -> Path`: `SCRIPT_DIR / "patches" / f"{name}-{now:%Y%m%d-%H%M%S}.patch"`
  - `apply_command(repo_path: Path, patch: Path, ignore_whitespace: bool) -> list[str]`: `["git", "-C", str(repo_path), "apply", *(["--ignore-whitespace"] if ignore_whitespace else []), str(patch)]`
  - `cmd_pull(repo: RepoConfig) -> None`

- [ ] **Step 1: Write the failing tests**

```python
def test_patch_path(self):
    p = sandbox.patch_path("app", datetime(2026, 12, 15, 9, 5, 7))
    self.assertEqual(p, sandbox.SCRIPT_DIR / "patches" / "app-20261215-090507.patch")

def test_apply_command(self):
    repo, patch = Path("C:/src/My App"), Path("C:/p/x.patch")
    self.assertEqual(sandbox.apply_command(repo, patch, False),
                     ["git", "-C", str(repo), "apply", str(patch)])
    self.assertEqual(sandbox.apply_command(repo, patch, True),
                     ["git", "-C", str(repo), "apply", "--ignore-whitespace", str(patch)])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run tests/test_sandbox.py`
Expected: FAIL, 2 new tests

- [ ] **Step 3: Implement `patch_path`, `apply_command`, `cmd_pull`**

Follow spec `pull` steps 1 to 6. Details:
- Step 1: `pi_exec(["git", "add", "-A"], workdir=dir)`, then `pi_exec(["git", "diff", "--binary", "--cached", "sandbox-base"], workdir=dir).stdout`. Write it with `Path.write_bytes` after `mkdir(parents=True, exist_ok=True)`.
- Step 4: run `--stat` and `--check` with `check=False` and `cwd=repo.path`. Use the absolute patch path.
- Step 5: container `git rev-parse sandbox-base` against host `git -C <path> rev-parse <branch>`.
- Step 6: print the apply command joined for display, with paths that contain spaces in double quotes.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run tests/test_sandbox.py`
Expected: PASS, 12 tests

- [ ] **Step 5: Verify spec checks 5 and 6**

`push sbx-test --replace`. In the container: change `a.txt`, add `c.txt`:
`docker compose exec -w /workspace/sbx-test pi sh -c 'echo changed >> a.txt; echo new > c.txt'`
`uv run sandbox.py pull sbx-test`: a file in `patches/`, stat shows 2 files, a check passes, the apply command is printed.
Open the patch and check that it has the two changes only. Do not apply yet.
`push sbx-test --replace`, then `pull sbx-test`: "No changes", no new file in `patches/`.

- [ ] **Step 6: Verify spec check 10 (line endings)**

`git -C $t config core.autocrlf` shows the host setting. If it is `true`, `a.txt` on the host has CRLF. Repeat step 5 with the change to `a.txt`. Record which check passed. Run the printed apply command in a copy of `$t` (`git clone $t "$t-copy"`, then apply there with `-C "$t-copy"`) and check that it applies. If `--ignore-whitespace` does not make it apply, stop and report to the user; do not invent another fix.

- [ ] **Step 7: Commit**

```powershell
git add -- sandbox.py tests/test_sandbox.py
git commit -m "feat: sandbox pull command"
```

---

### Task 5: `update`

**Files:**
- Modify: `sandbox.py`

**Interfaces:**
- Consumes: `copied_bundle` (Task 3), `pi_exec`, `container_dir_exists`, `resolve_branch` (Task 2).
- Produces: `cmd_update(repo: RepoConfig, *, discard: bool) -> None`

- [ ] **Step 1: Implement `cmd_update`**

Follow spec `update` steps 1 to 8. Details:
- Step 2: work exists if `git status --porcelain` output is not empty, or `git rev-list --count sandbox-base..HEAD` is not `0`.
- Step 3 message: the exact order from the spec, ending with `update <name> --discard`.
- Step 6: in the `copied_bundle` block: `git fetch <bundle> <branch>`, `git merge --ff-only FETCH_HEAD`, `git tag -f sandbox-base`.
- Step 7: if the merge fails, raise `ToolError` that suggests `push <name> --replace`. Include git's error.

- [ ] **Step 2: Verify spec check 7**

With the changes from Task 4 step 5 in the container: `uv run sandbox.py update sbx-test`.
Expected: stops with the step 3 message, exit code 1, container unchanged.

- [ ] **Step 3: Verify spec check 8**

`pull sbx-test`. Apply the patch on the host test repository and commit it. `update sbx-test --discard`.
Expected: `git log` in the container shows the host commit at the top; `git status` is clean; `git rev-parse sandbox-base` equals the host head. `pull sbx-test`: "No changes".

- [ ] **Step 4: Verify spec check 9**

On the host: `git -C $t commit --amend -m changed` (throwaway repository). `update sbx-test --discard`.
Expected: stops and suggests `push sbx-test --replace`.

- [ ] **Step 5: Check that no bundle is left**

`docker compose exec pi ls /tmp` and `%TEMP%`: no `sandbox-*.bundle`, also after step 4 failed.

- [ ] **Step 6: Commit**

```powershell
git add -- sandbox.py
git commit -m "feat: sandbox update command"
```

---

### Task 6: README and cross-shell check

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add a "Tooling" section to `README.md`, after section 4.4**

In the README's style (short sentences, tables). Content:
- Setup: install uv (Windows and Mac installer commands, version 0.13.15), copy `sandbox.example.yaml` to `sandbox.yaml`, edit the paths.
- The three commands with their options, and the order: `push`, work with Pi, `pull`, review, apply, commit on the host, `update --discard`.
- That `push` makes the `chown` step and the tag in section 4.1 unnecessary.
- That the tool never applies a patch, and that the patch is the gate.
- Rows in section 8 for the tool's main errors: `pi` not running, name not in `sandbox.yaml`, folder exists (use `--replace`), secret files, work in the container (use `pull`, then `update --discard`).
- Sections 4.1 to 4.3 stay as the manual procedure.

- [ ] **Step 2: Verify spec checks 11 and 12**

From PowerShell and from Git Bash: `uv run sandbox.py push sbx-test --replace`, change a file in the container, `uv run sandbox.py pull sbx-test`.
Expected: the same result in both shells. No `MSYS_NO_PATHCONV` is necessary in Git Bash. Mac: not available on this machine; record as not tested.
Stop `pi`; each command gives the not-running error. Start `pi` again and send the token.

- [ ] **Step 3: Run all unit tests**

Run: `uv run tests/test_sandbox.py`
Expected: PASS, 12 tests

- [ ] **Step 4: Clean up**

Remove the throwaway repositories, their entries in `sandbox.yaml`, `/workspace/sbx-test` and `/workspace/sbx-empty` in the container, and test patches in `patches/`.

- [ ] **Step 5: Commit**

```powershell
git add -- README.md
git commit -m "docs: sandbox tool setup and usage"
```
