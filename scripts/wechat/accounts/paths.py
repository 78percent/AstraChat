"""Resolve account workspaces from opaque registry IDs, never browser paths."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from scripts.paths import ROOT


def validate_account_id(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise ValueError("invalid_account_id")
    return value


@dataclass(frozen=True)
class AccountPaths:
    account_id: str
    root: Path
    bridge: Path
    astrbot: Path
    offline: Path
    config: Path
    permissions: Path
    status: Path
    discoveries: Path
    model_env: Path


def resolve_account_paths(account_id: str, root: Path = ROOT) -> AccountPaths:
    identity = validate_account_id(account_id)
    project = Path(root).resolve()
    accounts = project / "runtime/wechat-native/accounts"
    directory = accounts / identity
    bridge = directory / "bridge"
    paths = AccountPaths(identity, directory, bridge, directory / "astrbot", directory / "offline",
                         bridge / "config.json", bridge / "permissions.json",
                         bridge / "managed-status.json", bridge / "discovered.json",
                         bridge / "model.env")
    # Existing junctions must not redirect an account or any owned directory.
    for path in (paths.root, paths.bridge, paths.astrbot, paths.offline, paths.config,
                 paths.permissions, paths.status, paths.discoveries, paths.model_env):
        if path.resolve() != path:
            raise ValueError("account_path_alias")
    return paths
