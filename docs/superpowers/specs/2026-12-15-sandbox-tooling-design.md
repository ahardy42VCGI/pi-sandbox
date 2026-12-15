# Sandbox tooling design: move work in and out of the Pi container

Date: 2026-12-15
Status: Approved by the user on 2026-12-15

## Intent

The Pi sandbox (this repository) runs the Pi coding agent in a locked-down container. Today, moving a repository in and getting the work out are manual steps in README sections 4.1 to 4.3. Those steps are easy to get wrong (an empty repository, a target folder that exists, a forgotten `chown`, a tag on the wrong commit), and on Windows they differ by shell.

The goal is a small tool that makes the sandbox practical for daily work on local repositories, while it keeps the one safety gate the design depends on: a person reads the patch before it touches the host repository.

Why the sandbox exists (from the user): Pi runs in the background with no approval step. The isolation has two purposes:

- Keep the blast radius small: Pi cannot change or delete files on the host.
- Prevent data from the host filesystem and the repository from going anywhere else, for example because of a prompt injection in content that Pi reads.

The tool must keep both. It moves data only between the host and the container, under the user's command, and it gives Pi no new path out.

## Goals

- One command to put a host repository into the running `pi` container, ready for Pi.
- One command to bring new host commits into the container copy, so that Pi works on current code.
- One command to get Pi's work out as a patch file, check that it applies, and show a summary.
- The repositories are named in a local YAML file. The file is not committed. An example file is committed.
- The same commands in PowerShell, Git Bash, and a Mac terminal.

## Non-goals

- Applying the patch to the host repository. The tool stops at a reviewable patch and prints the command to apply it.
- Committing or pushing in the host repository.
- Copying uncommitted host changes into the container. Only committed content goes in.
- Sending or renewing the Entra ID token (README section 3).
- Starting Pi or a shell in the container.
- Building or starting the containers.
- More than one sandbox stack at a time.

## Anti-goals (failures even if the tool works)

- Any path by which container-controlled content runs on the host. The container's `.git` folder (hooks, config, attributes) must never be copied to the host. The patch is the only thing that comes out.
- Host `.git` configuration (hooks, credentials, remotes) going into the container.
- Any change to the host repository: no apply, no checkout, no staging, no writes in its folder.
- Opening network paths for the container. The tool must not need changes to `allowlist.txt`.

## Constraints

- Host platforms: Windows 11 (PowerShell 5.1 and Git Bash) and macOS. The container is Linux.
- The `pi` container has no network except the Foundry host. All transfer must use `docker compose cp` or stdin and stdout of `docker compose exec`.
- In the container, the user is `node` with no capabilities. A file that `docker compose cp` writes is owned by `root`.
- The container has no git identity (`user.name`, `user.email`).
- Git Bash rewrites arguments that start with `/` when it starts a Windows program. The tool must not depend on the shell to pass container paths.
- PowerShell 5.1 corrupts binary data in a pipeline between programs. The tool must not depend on shell pipelines.
- Organization rules: no admin rights, no machine-wide installs, new dependencies need approval, no secrets in files that are committed.

## Approaches

| Approach | Trade-off | Result |
|---|---|---|
| A. Python script, PyYAML installed in a `.venv` from a pinned `requirements.txt` | Usual Python setup. Two setup commands for each person. | Not selected |
| B. Python script with inline dependency metadata (PEP 723), run with `uv run` | One tool (uv) to install on the host. No venv to manage. Dependencies are locked next to the script. | **Selected** by the user: "cleaner than a requirements.txt" |
| C. Node script with the `yaml` package | Node is not more common than Python on the hosts, and it also needs an install step. | Not selected |
| PowerShell and bash scripts | Neither can read YAML without add-ons. Two copies of all logic. | Dropped |

Python calls `docker` and `git` directly with argument lists (no shell). This removes the Git Bash path problem and the PowerShell binary pipeline problem for all three shells.

What goes into the container:

| Option | Trade-off | Result |
|---|---|---|
| Full branch history (git bundle) | Pi can use `git log` and `git blame`. `update` is a simple fetch. All history goes in, including old commits that held a secret. | **Selected** by the user |
| Current files only (one start commit) | Less data in the container. No history for Pi. More code for `update`. | Not selected |

The model endpoint can receive anything in the container. This is an accepted risk (README section 9). The secret-file check in `push` covers only the current files.

## Design

### Files

| File | Committed | Purpose |
|---|---|---|
| `sandbox.py` | Yes | The tool. PEP 723 header: `requires-python = ">=3.10"`, `dependencies = ["pyyaml"]` with a version pin. |
| `sandbox.py.lock` | Yes | Made by `uv lock --script sandbox.py`. Locks PyYAML. |
| `sandbox.example.yaml` | Yes | Example configuration with comments. |
| `sandbox.yaml` | No (`.gitignore`) | The user's configuration. |
| `patches/` | No (`.gitignore` already has `*.patch`; add `patches/`) | Patch files from `pull`. |
| `README.md` | Yes | New "Tooling" section with setup and the three commands. Sections 4.1 to 4.3 stay as the manual procedure. |

The tool runs `docker compose` with the working directory set to the folder of `sandbox.py`, so it finds `compose.yaml` from any current directory.

### Configuration

`sandbox.yaml` is next to `sandbox.py`. Option `--config PATH` overrides the location.

```yaml
repos:
  pii-classifier:                 # name for the command line and the container folder
    path: C:/Users/me/src/power-bi-pii-classifier
    branch: main                  # optional; default: the current branch of the host repository
```

Rules:

- `name` must match `^[A-Za-z0-9._-]+$`. The container folder is `/workspace/<name>`.
- `path` must be a git repository on the host. `~` is expanded.
- Unknown keys are an error, so that spelling mistakes are found.

### Commands

`uv run sandbox.py <command> <name> [options]`

All commands first check that the `pi` service is running (`docker compose ps --status running --services`). If it is not running, the tool stops with the command to start it.

#### `push <name> [--replace] [--allow-secret-files]`

Put the host repository into the container, with its full branch history.

1. Check the host repository: it is a git repository, the branch exists and has at least one commit. If the working tree has uncommitted changes, print a warning that they are not copied, and continue.
2. Secret-file check: list the files in the head commit of the branch (`git ls-tree -r --name-only <branch>`). If a file name matches `.env`, `.env.*`, `*.pem`, `*.key`, `*.pfx`, `*.p12`, or `id_rsa*`, stop and list the files. `--allow-secret-files` continues anyway. History is not scanned; that needs an additional tool.
3. If `/workspace/<name>` exists in the container, stop with an error, unless `--replace` is given. With `--replace`, print a warning that Pi's work in the container that was not pulled is lost, then remove the folder.
4. On the host, `git bundle create <temp file> <branch>` in a temporary directory outside the repository.
5. `docker compose cp` the bundle to `/tmp/sandbox-<name>.bundle` in the container.
6. In the container, as `node`: `git clone --branch <branch> /tmp/sandbox-<name>.bundle /workspace/<name>`, then `git remote remove origin`, then `git tag sandbox-base`.
7. Remove the bundle on the host and in the container, also when a step fails.
8. Print the next steps: send the token if necessary, and the command to start Pi in that folder.

Because `git clone` runs as `node`, `node` owns all files. The README `chown` step is not necessary. A clone from a bundle has none of the host's hooks, config, or remotes.

#### `update <name> [--discard]`

Bring new host commits into the container copy, and move the start point.

1. Check that `/workspace/<name>` exists.
2. Check for work in the container since `sandbox-base`: uncommitted changes (`git status --porcelain`) or commits (`git rev-list sandbox-base..HEAD`).
3. If there is work and `--discard` is not given, stop. Print: run `pull`, review and apply the patch on the host, commit on the host, then run `update --discard`.
4. If there is work and `--discard` is given, print a warning, then `git reset --hard sandbox-base` and `git clean -fd` in the container. Ignored files (for example `.venv`, `node_modules`) stay.
5. Make and copy a bundle of the host branch, as in `push` steps 4 and 5.
6. In the container: `git fetch /tmp/sandbox-<name>.bundle <branch>`, then `git merge --ff-only FETCH_HEAD`, then `git tag -f sandbox-base`.
7. If the merge is not a fast-forward (the host branch does not contain `sandbox-base`, for example after a rebase on the host), stop and suggest `push --replace`.
8. Remove the bundle on the host and in the container, also when a step fails.

The intended order: `pull`, review and apply the patch on the host, commit on the host, then `update --discard`. The container then starts again from the new host commit. Parts of a patch that the user rejected do not come back in later patches. The patch file in `patches/` stays as the record.

#### `pull <name>`

Get Pi's work out as a patch. The tool never applies it.

1. In the container: `git add -A`, then `git diff --binary --cached sandbox-base`. The tool reads the patch from stdout of `docker compose exec -T` as bytes. No file is written in the container.
2. If the patch is empty, print "No changes" and stop. No file is written.
3. Write the patch to `patches/<name>-<YYYYMMDD-HHMMSS>.patch` in this repository.
4. In the host repository, run `git apply --stat <patch>` and `git apply --check <patch>`. These commands read the repository and do not change it. If `--check` fails, run `git apply --check --ignore-whitespace <patch>` (line endings: the container has LF; a Windows host with `core.autocrlf=true` has CRLF). Print which check passed. If neither passes, print the git error.
5. Compare the commit of `sandbox-base` in the container with the head of the configured branch on the host. If they are different, print a warning that the patch was made against a different commit.
6. Print the path of the patch and the command to apply it after review: `git -C <path> apply [--ignore-whitespace] <patch>`, with the option only if step 4 needed it.

The patch includes all changes since `sandbox-base`: Pi's commits in the container (if any) and the uncommitted changes.

### Output and errors

- Each step prints one short line, so that the user can see where a failure occurred.
- If a `git` or `docker` command fails, the tool prints the command and its error output, and exits with a code that is not zero.
- The tool does not print file contents or the token.

### Verification

There is no test framework in this repository. Per the organization rules, the tool does not add one. Verification is manual, against the real container and a throwaway local repository:

1. `push` a repository with two commits. Check the files, the owner (`node`), the full history (`git log`), the tag, and that there is no `origin` remote.
2. `push` again without `--replace`: error. With `--replace`: new copy.
3. `push` an empty repository (no commits): clear error.
4. `push` a repository with a committed `.env`: stops and lists the file. With `--allow-secret-files`: continues.
5. Change a file and add a file in the container. `pull`: a patch is written, `--stat` and `--check` pass.
6. `pull` with no changes: "No changes", no file.
7. With work in the container, `update`: stops with the message from `update` step 3.
8. Apply the patch on the host and commit. `update --discard`: the container has the host commit, no other changes, and the tag moved. `pull`: "No changes".
9. Rebase the host branch so that it does not contain `sandbox-base`. `update --discard`: stops and suggests `push --replace`.
10. On a Windows host repository with `core.autocrlf=true`: `pull` reports which check passed and prints the matching apply command. The printed command applies the patch.
11. Stop the `pi` container. Each command: clear error.
12. Run steps 1 and 5 from PowerShell, Git Bash, and (when available) a Mac terminal.
13. After each test, no bundle is left in the host temporary directory or in `/tmp` in the container.

## Left to the builder

- Code structure inside `sandbox.py` (functions, argument parser).
- The PyYAML version pin and the `exclude-newer` date, if used.
- The exact text of messages.
- The README text, in the same style as the README (short sentences, tables for symptoms).

## Calls made by the designer (not decided by the user)

- `push` stops on secret file names in the current files. History is not scanned.
- `update` refuses when the container has work, unless `--discard` is given. With `--discard`, the container copy is reset to the new host commit.
- On a line-ending failure, `pull` tries `--ignore-whitespace` and prints the command that matches. That this option handles CRLF context lines must be confirmed in verification step 10.
- Patches go to `patches/` in this repository. The location is not configurable.
- Uncommitted host changes are not copied. `push` warns about them.

## Decisions on setup (from the user, 2026-12-15)

- Install uv on the host with the Astral user-scope installer. The change to the user PATH is authorized.
- Package sources: public PyPI for PyYAML, and a Python build from GitHub if a host has no Python, are permitted. No internal mirror.
