# `pull --commits`: keep Pi's commits

Date: 2026-12-18. Status: approved.

## Intent

`pull` writes one squashed diff, so Pi's separate commits and their messages are lost. Pi often makes several commits. The user wants to keep them as separate commits on the host, so history shows Pi's steps and single steps can be reviewed or reverted.

## Goals

- `uv run sandbox.py pull <name> --commits` writes Pi's commits since `sandbox-base` to one mbox file, `patches/<name>-<date>-<time>.mbox`.
- Shows the commit subjects, a file summary, an apply check, the moved-base warning, and the command to apply it (`git -C <repo> am [--ignore-whitespace] <file>`), plus `git am --abort` for recovery.
- Default `pull` is unchanged.

## Non-goals

- Applying anything to the host repository. The file is still the gate.
- Rewriting the author. `git am` keeps the author from the container; the host user is the committer.
- Changes to `push` or `update`. `update --discard` already works, because the host branch still contains `sandbox-base`.

## Rules

- Uncommitted changes in the container (`git status --porcelain` not empty): stop. Tell the user to have Pi commit, or to use plain `pull`. (User's choice, option 1.)
- No commits since `sandbox-base`: say so, write no file.
- The apply check uses the combined diff of the commits (`git diff --binary sandbox-base HEAD`) with `git apply --check`, the same as plain `pull`, including the `--ignore-whitespace` retry.
- Text from the container (subjects, git output) goes through `clean_text`, as today.

## Approaches

| Approach | Trade-off | Decision |
|---|---|---|
| `git format-patch --stdout sandbox-base..HEAD` to an mbox, applied with `git am` | Standard git. Readable text file. Keeps messages, authors, order. | **Selected** |
| Git bundle of the commits, fetched on the host | Keeps exact commits, but it is binary and can't be read as the review gate. | Rejected |
| Separate patch file per commit | Same content, more files to handle. | Rejected |

For uncommitted changes, the user chose "stop" over "write a second patch" or "ignore with a warning".

## Left to the builder

- Function layout in `sandbox.py`, test structure, and README wording.
