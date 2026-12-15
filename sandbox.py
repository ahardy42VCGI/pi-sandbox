# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pyyaml==6.0.5",
# ]
# ///
"""Move a host repository in and out of the Pi sandbox container."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent

NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
TOP_KEYS = {"repos"}
REPO_KEYS = {"path", "branch"}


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
