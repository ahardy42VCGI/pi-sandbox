# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pyyaml==6.0.5",
# ]
# ///
"""Move a host repository in and out of the Pi sandbox container."""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent

NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
TOP_KEYS = {"repos"}
REPO_KEYS = {"path", "branch"}
SECRET_PATTERNS = [".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*"]
SERVICE = "pi"


class ToolError(Exception):
    """An error to show to the user."""


@dataclass(frozen=True)
class RepoConfig:
    name: str
    path: Path
    branch: str | None


def load_config(path: Path) -> dict[str, RepoConfig]:
    if not path.is_file():
        raise ToolError(
            f"Configuration file not found: {path}\n"
            f"Copy sandbox.example.yaml to sandbox.yaml and edit it."
        )
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ToolError(f"{path}: not valid YAML: {e}") from None

    if not isinstance(data, dict):
        raise ToolError(f"{path}: expected a 'repos' mapping at the top level.")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise ToolError(f"{path}: unknown keys: {', '.join(sorted(map(str, unknown)))}")
    repos = data.get("repos")
    if not isinstance(repos, dict) or not repos:
        raise ToolError(f"{path}: 'repos' must list at least one repository.")

    result: dict[str, RepoConfig] = {}
    for name, entry in repos.items():
        name = "" if name is None else str(name)
        if not NAME_RE.match(name) or name in (".", ".."):
            raise ToolError(
                f"{path}: repository name {name!r} is not valid. "
                f"Use letters, digits, '.', '_' and '-' only."
            )
        if not isinstance(entry, dict):
            raise ToolError(f"{path}: repository {name!r} must be a mapping with 'path'.")
        unknown = set(entry) - REPO_KEYS
        if unknown:
            raise ToolError(
                f"{path}: repository {name!r} has unknown keys: "
                f"{', '.join(sorted(map(str, unknown)))}"
            )
        if not entry.get("path"):
            raise ToolError(f"{path}: repository {name!r} has no 'path'.")
        branch = entry.get("branch")
        result[name] = RepoConfig(
            name=name,
            path=Path(os.path.expanduser(str(entry["path"]))),
            branch=None if branch is None else str(branch),
        )
    return result


def clean_text(text: str) -> str:
    """Replace terminal control characters (except newline and tab) with '?'.

    Text from the container (git errors, file names in the patch summary) must not be
    able to move the cursor, erase lines, or fake output in the user's terminal.
    """
    return "".join(
        c if c in "\n\t" or not (ord(c) < 32 or 0x7F <= ord(c) <= 0x9F) else "?"
        for c in text
    )


def info(message: str) -> None:
    print(clean_text(message), flush=True)


def run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    input: bytes | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run a command without a shell. Output is captured as bytes."""
    try:
        result = subprocess.run(cmd, cwd=cwd, input=input, capture_output=True)
    except FileNotFoundError:
        raise ToolError(f"Program not found: {cmd[0]}. Is it installed and on the PATH?") from None
    if check and result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise ToolError(f"Command failed: {' '.join(cmd)}\n{stderr}")
    return result


def pi_exec(
    args: list[str],
    *,
    workdir: str | None = None,
    input: bytes | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run a command in the pi container as its default user (node)."""
    cmd = ["docker", "compose", "exec", "-T"]
    if workdir:
        cmd += ["-w", workdir]
    cmd += [SERVICE, *args]
    return run(cmd, cwd=SCRIPT_DIR, input=input, check=check)


def ensure_pi_running() -> None:
    out = run(
        ["docker", "compose", "ps", "--status", "running", "--services"], cwd=SCRIPT_DIR
    ).stdout.decode("utf-8", errors="replace")
    if SERVICE not in out.split():
        raise ToolError(
            f"The '{SERVICE}' container is not running. Start it in {SCRIPT_DIR} with:\n"
            f"  docker compose up -d\n"
            f"Then send the token (README section 3)."
        )


def container_dir(repo: RepoConfig) -> str:
    return f"/workspace/{repo.name}"


def container_dir_exists(repo: RepoConfig) -> bool:
    return pi_exec(["test", "-d", container_dir(repo)], check=False).returncode == 0


def host_git(repo: RepoConfig, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return run(["git", "-C", str(repo.path), *args], check=check)


def resolve_branch(repo: RepoConfig) -> str:
    if not repo.path.is_dir():
        raise ToolError(f"{repo.name}: folder not found: {repo.path}")
    if host_git(repo, "rev-parse", "--git-dir", check=False).returncode != 0:
        raise ToolError(f"{repo.name}: not a git repository: {repo.path}")
    branch = repo.branch
    if branch is None:
        r = host_git(repo, "symbolic-ref", "--short", "HEAD", check=False)
        if r.returncode != 0:
            raise ToolError(
                f"{repo.name}: no current branch in {repo.path}. Set 'branch' in sandbox.yaml."
            )
        branch = r.stdout.decode("utf-8").strip()
    r = host_git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}",
                 check=False)
    if r.returncode != 0:
        raise ToolError(
            f"{repo.name}: branch '{branch}' in {repo.path} does not exist or has no commits.\n"
            f"Make a first commit, for example: git commit --allow-empty -m \"Initial commit\""
        )
    return branch


def find_secret_files(paths: list[str]) -> list[str]:
    # Case-insensitive: Windows and macOS file systems treat .ENV and .env the same.
    return [
        p for p in paths
        if any(fnmatch.fnmatchcase(PurePosixPath(p).name.lower(), pat) for pat in SECRET_PATTERNS)
    ]


def branch_warning(repo: RepoConfig, branch: str) -> str | None:
    """A warning if the host has another branch checked out than the configured one."""
    r = host_git(repo, "symbolic-ref", "--short", "HEAD", check=False)
    current = r.stdout.decode("utf-8", errors="replace").strip() if r.returncode == 0 else ""
    if current == branch:
        return None
    shown = f"branch '{current}'" if current else "a detached HEAD"
    return (f"Warning: {repo.path} has {shown} checked out, not '{branch}'. "
            f"Checks and 'git apply' use the checked-out files.")


@contextlib.contextmanager
def copied_bundle(repo: RepoConfig, branch: str) -> Iterator[str]:
    """Bundle the host branch, stream it into the container, yield its container path.

    The bundle goes in through stdin, so that the file is owned by node and node can
    remove it from /tmp (sticky). Both copies are removed afterwards, also on error.
    """
    target = f"/tmp/sandbox-{repo.name}.bundle"
    with tempfile.TemporaryDirectory() as tmp:
        host_file = Path(tmp) / f"sandbox-{repo.name}.bundle"
        run(["git", "-C", str(repo.path), "bundle", "create", "--quiet", str(host_file), branch])
        try:
            data = host_file.read_bytes() if host_file.exists() else b""
            pi_exec(["sh", "-c", 'umask 077; cat > "$0"', target], input=data)
            yield target
        finally:
            pi_exec(["rm", "-f", target], check=False)


def cmd_push(repo: RepoConfig, *, replace: bool, allow_secret_files: bool) -> None:
    branch = resolve_branch(repo)
    dest = container_dir(repo)

    warning = branch_warning(repo, branch)
    if warning:
        info(warning)
    if host_git(repo, "status", "--porcelain").stdout.strip():
        info(f"Warning: uncommitted changes in {repo.path} are not copied.")

    names = host_git(repo, "ls-tree", "-r", "--name-only", "-z", branch).stdout
    files = [n for n in names.decode("utf-8", errors="replace").split("\0") if n]
    secrets = find_secret_files(files)
    if secrets and not allow_secret_files:
        listed = "\n".join(f"  {s}" for s in secrets)
        raise ToolError(
            f"{repo.name}: branch '{branch}' has files that look like secrets:\n{listed}\n"
            f"Remove them from the repository, or use --allow-secret-files to copy anyway."
        )
    if secrets:
        info(f"Warning: copying {len(secrets)} file(s) that look like secrets (--allow-secret-files).")

    if container_dir_exists(repo):
        if not replace:
            raise ToolError(
                f"{dest} already exists in the container.\n"
                f"Use 'pull' to save Pi's work first, then 'push {repo.name} --replace'."
            )
        info(f"Removing {dest} (--replace). Work in it that was not pulled is lost.")
        pi_exec(["rm", "-rf", dest])

    info(f"Copying branch '{branch}' of {repo.path} into {dest} ...")
    with copied_bundle(repo, branch) as bundle:
        pi_exec(["git", "clone", "--quiet", "--branch", branch, bundle, dest])
    pi_exec(["git", "remote", "remove", "origin"], workdir=dest)
    pi_exec(["git", "tag", "sandbox-base"], workdir=dest)

    info(f"Done. {dest} is at the head of '{branch}', tagged sandbox-base.")
    info("Next: send the token if necessary (README section 3), then start Pi:")
    info(f"  docker compose exec -w {dest} pi pi --model foundry/YOUR-DEPLOYMENT-NAME")


def cmd_update(repo: RepoConfig, *, discard: bool) -> None:
    branch = resolve_branch(repo)
    dest = require_container_dir(repo)

    dirty = pi_exec(["git", "status", "--porcelain"], workdir=dest).stdout.strip()
    ahead = pi_exec(["git", "rev-list", "--count", "sandbox-base..HEAD"],
                    workdir=dest).stdout.decode().strip()
    has_work = bool(dirty) or ahead != "0"
    if has_work and not discard:
        raise ToolError(
            f"{dest} has work since sandbox-base. Do this first:\n"
            f"  1. uv run sandbox.py pull {repo.name}\n"
            f"  2. Review the patch, apply it on the host, and commit on the host.\n"
            f"  3. uv run sandbox.py update {repo.name} --discard"
        )
    if has_work:
        info(f"Discarding the work in {dest} (--discard). The patch in patches/ is the record.")
        pi_exec(["git", "reset", "--quiet", "--hard", "sandbox-base"], workdir=dest)
        pi_exec(["git", "clean", "-fdq"], workdir=dest)

    info(f"Bringing '{branch}' of {repo.path} into {dest} ...")
    with copied_bundle(repo, branch) as bundle:
        pi_exec(["git", "fetch", "--quiet", bundle, branch], workdir=dest)
        merge = pi_exec(["git", "merge", "--ff-only", "--quiet", "FETCH_HEAD"],
                        workdir=dest, check=False)
        if merge.returncode != 0:
            raise ToolError(
                f"'{branch}' on the host does not contain sandbox-base (for example, after a "
                f"rebase on the host). Use 'push {repo.name} --replace'.\n"
                + merge.stderr.decode("utf-8", errors="replace").strip()
            )
    pi_exec(["git", "tag", "-f", "sandbox-base"], workdir=dest)
    info(f"Done. {dest} is at the head of '{branch}', tagged sandbox-base.")


def patch_path(name: str, now: datetime, suffix: str = ".patch") -> Path:
    return SCRIPT_DIR / "patches" / f"{name}-{now:%Y%m%d-%H%M%S}{suffix}"


def apply_command(repo_path: Path, patch: Path, ignore_whitespace: bool,
                  am: bool = False) -> list[str]:
    # Forward slashes: Git Bash drops unquoted backslashes; git accepts / on Windows.
    return ["git", "-C", repo_path.as_posix(), "am" if am else "apply",
            *(["--ignore-whitespace"] if ignore_whitespace else []), patch.as_posix()]


SAFE_ARG_RE = re.compile(r"^[A-Za-z0-9._/=-]+$")


def display_command(cmd: list[str]) -> str:
    """Join for display. Single quotes work in PowerShell, Git Bash, and zsh, and stop
    '$' expansion."""
    return " ".join(c if SAFE_ARG_RE.match(c) else "'" + c.replace("'", "''") + "'"
                    for c in cmd)


def require_container_dir(repo: RepoConfig) -> str:
    dest = container_dir(repo)
    if not container_dir_exists(repo):
        raise ToolError(f"{dest} does not exist in the container. Use 'push {repo.name}' first.")
    return dest


def cmd_pull(repo: RepoConfig, *, commits: bool = False) -> None:
    branch = resolve_branch(repo)
    dest = require_container_dir(repo)
    if commits:
        pull_commits(repo, branch, dest)
        return

    pi_exec(["git", "add", "-A"], workdir=dest)
    patch = pi_exec(["git", "diff", "--binary", "--cached", "sandbox-base"], workdir=dest).stdout
    if not patch.strip():
        info(f"No changes in {dest} since sandbox-base. No patch written.")
        return

    path = patch_path(repo.name, datetime.now())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(patch)
    info(f"Patch saved: {path}")

    ignore_ws = report_apply_check(repo, branch, dest, path)
    info("Read the patch. To apply it after review:")
    info(f"  {display_command(apply_command(repo.path, path, ignore_ws))}")


def pull_commits(repo: RepoConfig, branch: str, dest: str) -> None:
    if pi_exec(["git", "status", "--porcelain"], workdir=dest).stdout.strip():
        raise ToolError(
            f"{dest} has uncommitted changes. Have Pi commit them, or use "
            f"'pull {repo.name}' without --commits."
        )
    count = pi_exec(["git", "rev-list", "--count", "sandbox-base..HEAD"],
                    workdir=dest).stdout.decode().strip()
    if count == "0":
        info(f"No commits in {dest} since sandbox-base. No file written.")
        return
    merges = pi_exec(["git", "rev-list", "--merges", "--count", "sandbox-base..HEAD"],
                     workdir=dest).stdout.decode().strip()
    if merges != "0":
        raise ToolError(
            f"{dest} has merge commits since sandbox-base, and 'git am' cannot apply them. "
            f"Use 'pull {repo.name}' without --commits."
        )

    mbox = pi_exec(["git", "format-patch", "--stdout", "--binary", "sandbox-base..HEAD"],
                   workdir=dest).stdout
    path = patch_path(repo.name, datetime.now(), ".mbox")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mbox)

    # Read the file the way 'git am' will, on the host. The container's git output can't
    # be trusted to describe it (for example, a commit message that holds a mail header).
    commits = mbox_commits(path)
    if str(len(commits)) != count:
        path.unlink()
        raise ToolError(
            f"The commits from {dest} read as {len(commits)} mail(s) for {count} commit(s). "
            f"A commit message may hold a mail header or a diff. Use 'pull {repo.name}' "
            f"without --commits, and read the patch."
        )
    info(f"Commits saved: {path}")
    info(f"{count} commit(s), as 'git am' will make them (author, subject):")
    for c in commits:
        info(f"  {c}")

    # Checked on the mbox itself, so the summary shows every change 'git am' applies,
    # one commit after the other.
    ignore_ws = report_apply_check(repo, branch, dest, path)

    info("Read the commits. To apply them after review:")
    info(f"  {display_command(apply_command(repo.path, path, ignore_ws, am=True))}")
    info(f"If a commit does not apply: "
         f"{display_command(['git', '-C', repo.path.as_posix(), 'am', '--abort'])}")


def mbox_commits(mbox: Path) -> list[str]:
    """Split the mbox with git's own mail parser and return 'Author <email>  Subject'
    for each mail, as 'git am' will read it."""
    with tempfile.TemporaryDirectory() as tmp:
        mails = Path(tmp) / "mails"
        mails.mkdir()
        run(["git", "mailsplit", f"-o{mails}", str(mbox)], cwd=Path(tmp))
        result = []
        for mail in sorted(mails.iterdir()):
            out = run(["git", "mailinfo", str(Path(tmp) / "msg"), str(Path(tmp) / "patch")],
                      cwd=Path(tmp), input=mail.read_bytes()).stdout
            fields = dict(line.split(": ", 1) for line in
                          out.decode("utf-8", errors="replace").splitlines() if ": " in line)
            result.append(f"{fields.get('Author', '')} <{fields.get('Email', '')}>  "
                          f"{fields.get('Subject', '')}")
        return result


def report_apply_check(repo: RepoConfig, branch: str, dest: str, path: Path) -> bool:
    """Print the summary and the apply check for the diff in path. Return True if it
    applies only with --ignore-whitespace."""
    warning = branch_warning(repo, branch)
    if warning:
        info(warning)

    stat = host_git(repo, "apply", "--stat", str(path), check=False)
    info(stat.stdout.decode("utf-8", errors="replace").rstrip())

    ignore_ws = False
    check = host_git(repo, "apply", "--check", str(path), check=False)
    if check.returncode == 0:
        info(f"Check: the patch applies to {repo.path}.")
    else:
        retry = host_git(repo, "apply", "--check", "--ignore-whitespace", str(path), check=False)
        if retry.returncode == 0:
            ignore_ws = True
            info(f"Check: the patch applies to {repo.path} only with --ignore-whitespace "
                 f"(line endings differ).")
        else:
            info(f"Check: the patch does NOT apply to {repo.path}:")
            info(check.stderr.decode("utf-8", errors="replace").rstrip())

    base = pi_exec(["git", "rev-parse", "sandbox-base"], workdir=dest).stdout.decode().strip()
    head = host_git(repo, "rev-parse", f"refs/heads/{branch}").stdout.decode().strip()
    if base != head:
        info(f"Warning: the patch was made against {base[:12]}, but '{branch}' on the host "
             f"is at {head[:12]}.")
    return ignore_ws


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sandbox.py",
        description="Move a host repository in and out of the Pi sandbox container.",
    )
    parser.add_argument(
        "--config", type=Path, default=SCRIPT_DIR / "sandbox.yaml",
        help="configuration file (default: sandbox.yaml next to this script)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("push", help="copy a host repository into the container")
    p.add_argument("name")
    p.add_argument("--replace", action="store_true",
                   help="remove the copy in the container first (unpulled work is lost)")
    p.add_argument("--allow-secret-files", action="store_true",
                   help="copy even if secret file names are found")

    p = sub.add_parser("update", help="bring new host commits into the container copy")
    p.add_argument("name")
    p.add_argument("--discard", action="store_true",
                   help="discard Pi's work in the container (pull it first)")

    p = sub.add_parser("pull", help="save Pi's work as a patch file (never applied)")
    p.add_argument("name")
    p.add_argument("--commits", action="store_true",
                   help="save Pi's commits as an mbox file for 'git am' "
                        "(needs no uncommitted changes)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        repo = config.get(args.name)
        if repo is None:
            raise ToolError(
                f"'{args.name}' is not in {args.config}. Known names: {', '.join(sorted(config))}"
            )
        ensure_pi_running()
        if args.command == "push":
            cmd_push(repo, replace=args.replace, allow_secret_files=args.allow_secret_files)
        elif args.command == "update":
            cmd_update(repo, discard=args.discard)
        else:
            cmd_pull(repo, commits=args.commits)
    except ToolError as e:
        print(clean_text(f"Error: {e}"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
