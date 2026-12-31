"""Shared guarded configuration writes, backups, and rollback."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets

PLUGIN = "astrbot_plugin_roleplay_gateway"
PLUGIN_FILE = f"astrbot/config/{PLUGIN}_config.json"


class ConfigurationError(Exception):
    """Static error codes only; never include configuration values."""


def checked_path(root: Path, relative: str) -> Path:
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ConfigurationError("path_outside_root")
    return path


def read_optional(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def atomic_replace(path: Path, data: bytes, expected: bytes | None) -> None:
    """Reserve absent targets exclusively, then replace complete bytes in the same directory."""
    if read_optional(path) != expected:
        raise ConfigurationError("runtime_changed_since_plan")
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(".gateway-" + secrets.token_hex(8) + ".tmp")
    reserved_new = False
    committed = False
    try:
        with staging.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is None:
            with path.open("xb"):
                pass
            reserved_new = True
        elif path.read_bytes() != expected:
            raise ConfigurationError("runtime_changed_since_plan")
        os.replace(staging, path)
        committed = True
    finally:
        staging.unlink(missing_ok=True)
        if reserved_new and not committed and read_optional(path) == b"":
            path.unlink()


def verify_read_only_guards(plan: dict) -> None:
    """Check declared project inputs without treating them as writable outputs.

    Call under the configuration lock before and after output replacements.
    These paths never enter backups or rollback; concurrent source edits belong
    to the caller and must be retained even when this configuration rolls back.
    """
    guards = plan.get("read_only_guards", {})
    if not isinstance(guards, dict):
        raise ConfigurationError("invalid_read_only_guards")
    if not guards:
        return
    root = plan.get("root")
    if not isinstance(root, Path) or not root.is_absolute():
        raise ConfigurationError("invalid_read_only_guard_root")
    try:
        root = root.resolve(strict=True)
        if not root.is_dir() or not plan["runtime"].resolve().is_relative_to(root):
            raise ConfigurationError("invalid_read_only_guard_root")
        outputs = {path.resolve() for path, _, _ in plan["files"]}
        for path, expected in guards.items():
            if not isinstance(path, Path) or not path.is_absolute() or not isinstance(expected, bytes):
                raise ConfigurationError("invalid_read_only_guards")
            if not path.is_relative_to(root):
                raise ConfigurationError("read_only_guard_outside_root")
            # Re-resolve on every check so a new symlink cannot escape the root
            # or turn an external input into a declared runtime output.
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root):
                raise ConfigurationError("read_only_guard_outside_root")
            if resolved in outputs:
                raise ConfigurationError("read_only_guard_conflicts_with_output")
            if not resolved.is_file() or path.read_bytes() != expected:
                raise ConfigurationError("read_only_guard_changed_since_plan")
    except (OSError, RuntimeError):
        raise ConfigurationError("read_only_guard_changed_since_plan") from None


@contextmanager
def config_lock(lock: Path):
    """OS-enforced non-blocking file lock that auto-releases if the process crashes."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    stream = lock.open("a+b")
    locked = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                if stream.seek(0, os.SEEK_END) == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
        except OSError as exc:
            raise ConfigurationError("configuration_locked") from exc
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        stream.close()
        if locked and os.name == "nt":
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass


def apply_plan(plan: dict) -> str:
    files = plan["files"]
    changes = [item for item in files if item[1] != item[2]]
    runtime = plan["runtime"]
    lock = checked_path(runtime, ".configure-gateway.lock")
    with config_lock(lock):
        verify_read_only_guards(plan)
        for path, before, _ in files:
            if not path.resolve().is_relative_to(runtime.resolve()):
                raise ConfigurationError("path_outside_root")
            if read_optional(path) != before:
                raise ConfigurationError("runtime_changed_since_plan")
        if not changes:
            return "already_configured"
        parent = checked_path(runtime, "backups")
        parent.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = parent / ("gateway-" + stamp + "-" + secrets.token_hex(4))
        backup.mkdir(mode=0o700)
        manifest = {"status": "prepared", "files": []}
        for path, before, _ in files:
            manifest["files"].append({"name": path.name, "existed": before is not None})
            if before is not None:
                with (backup / path.name).open("xb") as saved:
                    saved.write(before)
                    saved.flush()
                    os.fsync(saved.fileno())
        (backup / "status.json").write_text(json.dumps(manifest), "utf-8")
        replaced = []
        try:
            for path, before, after in changes:
                verify_read_only_guards(plan)
                atomic_replace(path, after, before)
                replaced.append((path, before, after))
            for path, _, after in files:
                if path.read_bytes() != after:
                    raise ConfigurationError("written_file_verification_failed")
            verify_read_only_guards(plan)
            manifest["status"] = "applied"
            (backup / "status.json").write_text(json.dumps(manifest), "utf-8")
            verify_read_only_guards(plan)
        except Exception as exc:
            incomplete = False
            for path, before, after in reversed(replaced):
                try:
                    if before is None:
                        if path.read_bytes() != after:
                            raise ConfigurationError("rollback_target_changed")
                        path.unlink()
                    else:
                        atomic_replace(path, before, after)
                except Exception:
                    incomplete = True
            code = "apply_failed_rollback_incomplete" if incomplete else "apply_failed_rolled_back"
            manifest["status"] = code
            try:
                (backup / "status.json").write_text(json.dumps(manifest), "utf-8")
            except OSError:
                pass
            raise ConfigurationError(code) from exc
        return "applied"
