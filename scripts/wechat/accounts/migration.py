"""Explicit legacy-native import. Importing this module performs no IO."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import inspect
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import time
import uuid
import zipfile

from scripts.paths import ROOT
from scripts.console_data_bridge import CONTAINER, manage_live
from scripts.configure_deepseek import ENV_NAME, SOURCE_ID, official_base, set_env_value
from plugins.astrbot_plugin_roleplay_gateway.model_profiles import DEEPSEEK_ID, model_id
from plugins.astrbot_plugin_roleplay_gateway.gate import native_group_id, native_person_id
from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from .configuration import PLUGIN_CONFIG, initialize_account, ensure_startable, _write_private, _private_json
from .paths import resolve_account_paths

PLUGIN = "plugin_data/astrbot_plugin_roleplay_gateway"
LEGACY_DATA = ROOT / "runtime/astrbot"
LEGACY_BRIDGE = ROOT / "runtime/wechat-native"
LEGACY_CONFIG = ROOT / "config/wechat-native-bridge.local.json"
COMPLETED = LEGACY_BRIDGE / "legacy-import.json"
PENDING = LEGACY_BRIDGE / "legacy-import.pending.json"
MAX_EXPORT = 256 * 1024 * 1024


def _object(path):
    value = json.loads(Path(path).read_text("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("legacy_configuration_invalid")
    return value


def _bindings(host, plugin):
    self_id = host.get("expected_self")
    if not isinstance(self_id, str) or not self_id.strip() or "@chatroom" in self_id:
        raise ValueError("legacy_identity_missing")
    self_id = self_id.strip()
    if native_person_id(self_id) is None:
        raise ValueError("legacy_identity_missing")
    if plugin.get("native_self_id") not in (None, "", self_id):
        raise ValueError("legacy_identity_mismatch")
    groups = list(host.get("allowed_rooms") or ([host["allowed_room"]] if host.get("allowed_room") else []))
    private = list(host.get("private_peers") or ([host["private_peer"]] if host.get("private_peer") else []))
    groups.extend(plugin.get("native_allowed_group_ids", []))
    private.extend(plugin.get("native_allowed_private_ids", []))
    if (any(native_group_id(peer) is None for peer in groups)
            or any(native_person_id(peer) is None or peer == self_id for peer in private)):
        raise ValueError("legacy_conversations_invalid")
    return self_id, list(dict.fromkeys(groups)), list(dict.fromkeys(private))


def _clean_status():
    path = LEGACY_BRIDGE / "bridge-status.json"
    if not path.exists():
        return
    status = _object(path)
    if any(status.get(key) for key in ("cleanup_required", "manual_recovery_required", "native_pending")):
        raise ValueError("legacy_native_cleanup_required")
    if status.get("connected") is True or status.get("stage") in ("starting", "running", "stopping"):
        raise ValueError("legacy_native_stop_required")


@contextmanager
def _legacy_lease(*, preview=False):
    """Use the same byte lock as the native host; preview never creates files."""
    path = LEGACY_BRIDGE / "bridge.lock"
    if preview and not path.exists():
        yield
        return
    if not preview:
        path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("r+b" if preview else "a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise ValueError("legacy_native_stop_required") from None
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ValueError("legacy_native_stop_required") from None
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def preview_legacy_import(registry=None) -> dict:
    if not LEGACY_CONFIG.is_file() or not (LEGACY_DATA / PLUGIN_CONFIG).is_file():
        return {"available": False, "importable": False, "reason": "legacy_configuration_missing"}
    try:
        host, plugin = _object(LEGACY_CONFIG), _object(LEGACY_DATA / PLUGIN_CONFIG)
        self_id, groups, private = _bindings(host, plugin)
        result = {"available": True, "selfId": self_id, "name": "导入的微信账号",
                  "groups": groups, "privateIds": private,
                  "counts": {"groups": len(groups), "private": len(private)},
                  "profile": plugin.get("console_profile", "deepseek"), "importable": True, "reason": ""}
        with _legacy_lease(preview=True):
            _clean_status()
        if COMPLETED.exists():
            result.update(imported=True)
        return result
    except (OSError, ValueError) as error:
        # Only known static diagnostics cross the public preview boundary.
        code = str(error)
        safe = code if code in ("legacy_identity_missing", "legacy_identity_mismatch", "legacy_conversations_invalid",
                                "legacy_native_stop_required", "legacy_native_cleanup_required") else "legacy_preview_unavailable"
        if "result" in locals():
            return {**result, "importable": False, "reason": safe}
        return {"available": True, "importable": False, "reason": safe}


def _container_state():
    import subprocess
    try:
        result = subprocess.run(["docker", "container", "ls", "--all", "--filter", "name=^/" + CONTAINER + "$",
                                 "--format", "{{.State}}"], capture_output=True, timeout=15,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("legacy_container_state_unknown") from None
    if result.returncode:
        raise ValueError("legacy_container_state_unknown")
    state = result.stdout.decode("utf-8").strip()
    if state in ("", "exited", "created", "dead"):
        return "stopped"
    if state == "running":
        return "running"
    raise ValueError("legacy_container_stop_required")


def _export_native(data, persona_root=None):
    """Self-contained: also sent verbatim to the owning legacy container."""
    from contextlib import closing
    import io
    import json
    from pathlib import Path
    import sqlite3
    import tempfile
    import zipfile
    data = Path(data).resolve()
    plugin = "plugin_data/astrbot_plugin_roleplay_gateway"
    config = "config/astrbot_plugin_roleplay_gateway_config.json"
    files = {config: (data / config).read_bytes(), "cmd_config.json": (data / "cmd_config.json").read_bytes()}
    features = data / plugin / "console-features.json"
    feature_bytes = features.read_bytes() if features.is_file() else None
    if feature_bytes is not None:
        files[plugin + "/console-features.json"] = feature_bytes
    for name in ("model-credentials.local.json", "search-credentials.local.json"):
        credentials = data / plugin / name
        if credentials.is_file():
            files[plugin + "/" + name] = credentials.read_bytes()
    personas = Path(persona_root).resolve() if persona_root else data / "roleplay/personas"
    for path in personas.rglob("*"):
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(personas):
            files["roleplay/personas/" + path.relative_to(personas).as_posix()] = path.read_bytes()
    native = data / plugin / "native"
    for path in native.rglob("*"):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(native):
            continue
        name = plugin + "/native/" + path.relative_to(native).as_posix()
        if path.name.endswith(("-wal", "-shm", "-journal")):
            continue
        if path.suffix == ".sqlite3":
            with tempfile.TemporaryDirectory(prefix="native-migration-") as temp:
                target = Path(temp) / "backup.sqlite3"
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as reader:
                    with closing(sqlite3.connect(target)) as writer:
                        reader.backup(writer)
                files[name] = target.read_bytes()
        elif path.suffix == ".json":
            files[name] = path.read_bytes()
    if (data / config).read_bytes() != files[config] or (features.read_bytes() if features.is_file() else None) != feature_bytes:
        raise ValueError("legacy_export_changed")
    if sum(map(len, files.values())) > 256 * 1024 * 1024 or len(files) > 10000:
        raise ValueError("legacy_export_too_large")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    return output.getvalue()


def _export(state):
    if state == "stopped":
        # Compose mounts legacy personas separately from runtime/astrbot.
        result = _export_native(LEGACY_DATA, ROOT / "runtime/roleplay/personas")
        if _container_state() != "stopped":
            raise ValueError("legacy_container_state_changed")
        return result
    import subprocess
    script = inspect.getsource(_export_native) + "\nimport sys\nsys.stdout.buffer.write(_export_native('/AstrBot/data'))\n"
    try:
        result = subprocess.run(["docker", "exec", "-i", CONTAINER, "python", "-"], input=script.encode("utf-8"),
                                capture_output=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("legacy_export_unavailable") from None
    if result.returncode or not result.stdout or len(result.stdout) > MAX_EXPORT:
        raise ValueError("legacy_export_unavailable")
    return result.stdout


def _unpack(payload, target):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        members = archive.infolist()
        if len(members) > 10000 or sum(item.file_size for item in members) > MAX_EXPORT:
            raise ValueError("legacy_export_too_large")
        names = set()
        for item in members:
            name = PurePosixPath(item.filename)
            destination = target.joinpath(*name.parts)
            if (item.filename in names or name.is_absolute() or ".." in name.parts or "\\" in item.filename
                    or not destination.resolve().is_relative_to(target.resolve())):
                raise ValueError("legacy_export_invalid")
            names.add(item.filename)
            _write_private(destination, archive.read(item))


def _hashes(paths):
    result = {}
    for root in (paths.astrbot, paths.bridge, paths.offline):
        for path in root.rglob("*"):
            if path.is_file():
                if path.is_symlink() or not path.resolve().is_relative_to(paths.root):
                    raise ValueError("legacy_destination_alias")
                result[path.relative_to(paths.root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _prepare_files(account, paths, extracted, host, original_plugin, backup):
    stage = paths.root / "legacy-import-stage"
    stage.mkdir(exist_ok=True)
    shutil.copytree(paths.astrbot, stage / "astrbot", dirs_exist_ok=True)
    shutil.copytree(paths.bridge, stage / "bridge", dirs_exist_ok=True)
    old = _object(extracted / PLUGIN_CONFIG)
    plugin_path = stage / "astrbot" / PLUGIN_CONFIG
    plugin = _object(plugin_path)
    shared = {"mode", "provider_id", "persona_id", "persona_name", "persona_filename", "persona_sha256",
              "reply_pacing", "send_timeout_seconds", "online_lookup", "vision", "message_aggregation"}
    for key, value in old.items():
        if key in shared or key.startswith("console_") or key.startswith("native_"):
            plugin[key] = value
    # Retain the destination's bridge credential and leave the imported account stopped.
    initial = _object(paths.astrbot / PLUGIN_CONFIG)
    plugin.update(native_enabled=False,
                  native_account_id=account["id"], native_session_id="", native_permission_revision="",
                  native_self_id=account["self_id"], native_bridge_token=initial["native_bridge_token"])
    _private_json(plugin_path, plugin)
    for relative in (Path("roleplay/personas"), Path(PLUGIN) / "native"):
        if (extracted / relative).is_dir():
            shutil.copytree(extracted / relative, stage / "astrbot" / relative, dirs_exist_ok=True)
    for name in ("model-credentials.local.json", "search-credentials.local.json", "console-features.json"):
        source = extracted / PLUGIN / name
        if source.is_file():
            _write_private(stage / "astrbot" / PLUGIN / name, source.read_bytes())
    framework = _object(stage / "astrbot/cmd_config.json")
    old_framework = _object(extracted / "cmd_config.json")
    source = next((entry for entry in old_framework.get("provider_sources", []) if entry.get("id") == SOURCE_ID), None)
    provider = next((entry for entry in old_framework.get("provider", []) if entry.get("id") == DEEPSEEK_ID), None)
    env = (stage / "bridge/model.env").read_bytes()
    key = ""
    for line in (backup / "astrbot.env").read_text("utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip().removeprefix("export ").strip() == ENV_NAME:
            key = value.strip().strip("\"'")
    if not key and source:
        keys = source.get("key", [])
        if keys and isinstance(keys[0], str) and not keys[0].startswith("$"):
            key = keys[0]
    if source and provider and key:
        source = {**source, "key": ["$" + ENV_NAME], "api_base": official_base(source.get("api_base")), "enable": True}
        provider = {**provider, "enable": True, "provider_source_id": SOURCE_ID}
        provider.pop("key", None)
        model_id("deepseek", provider.get("model"))
        framework.update(provider_sources=[source], provider=[provider])
        env = set_env_value(env, key)
    elif plugin.get("console_profile", "deepseek") == "deepseek":
        raise ValueError("legacy_model_configuration_incomplete")
    _private_json(stage / "astrbot/cmd_config.json", framework)
    _write_private(stage / "bridge/model.env", env)
    ensure_startable(replace(paths, astrbot=stage / "astrbot", model_env=stage / "bridge/model.env"))
    bridge = _object(stage / "bridge/config.json")
    bridge.update(upstream_commit=host.get("upstream_commit", bridge["upstream_commit"]))
    _private_json(stage / "bridge/config.json", bridge)
    voice = ROOT / "config/wechat-voice.local.json"
    if voice.is_file():
        _write_private(stage / "bridge/voice-config.json", voice.read_bytes())
    from contextlib import closing
    for name in ("bridge-ledger.sqlite3", "scheduled-ledger.sqlite3"):
        source_path = LEGACY_BRIDGE / name
        if source_path.is_file():
            target = stage / "bridge" / name
            with closing(sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as reader:
                with closing(sqlite3.connect(target)) as writer:
                    reader.backup(writer)
    self_id, groups, private = _bindings(host, original_plugin)
    responding = original_plugin.get("native_enabled") is True and host.get("enabled") is True
    host_groups = host.get("allowed_rooms") or ([host["allowed_room"]] if host.get("allowed_room") else [])
    host_private = host.get("private_peers") or ([host["private_peer"]] if host.get("private_peer") else [])
    plugin_groups, plugin_private = original_plugin.get("native_allowed_group_ids", []), original_plugin.get("native_allowed_private_ids", [])
    return stage, [{"kind": kind, "peer_id": peer,
                    "enabled": responding and peer in host_peers and peer in plugin_peers}
                   for kind, peers, host_peers, plugin_peers in (("group", groups, host_groups, plugin_groups),
                                                               ("private", private, host_private, plugin_private))
                   for peer in peers]


def _finish_preparation(registry, pending):
    account = registry.get_account(pending["account_id"])
    paths = resolve_account_paths(account["id"])
    if _hashes(paths) != pending["baseline"] or registry.list_conversations(account["id"]):
        raise ValueError("legacy_import_destination_changed")
    backup = LEGACY_BRIDGE / "migration-backups" / pending["backup_id"]
    stage, conversations = _prepare_files(account, paths, backup / "export", _object(backup / "bridge-config.json"),
                                          _object(backup / "plugin-config.json"), backup)
    pending.update(phase="installing", conversations=conversations,
                   desired={path.relative_to(stage).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in stage.rglob("*") if path.is_file()})
    atomic_json(PENDING, pending)
    return pending


def _initialize_destination(registry, pending):
    account = registry.get_account(pending["account_id"])
    paths = resolve_account_paths(account["id"])
    native = paths.astrbot / PLUGIN / "native"
    if (registry.list_conversations(account["id"]) or paths.status.exists()
            or any(native.rglob("*.sqlite3")) or any(path.is_file() for path in paths.offline.rglob("*"))):
        raise ValueError("legacy_import_destination_changed")
    # Initialization only fills missing files, so an interrupted first setup can
    # resume while the pending-account guard prevents console edits and startup.
    initialize_account(account, paths)
    pending.update(phase="exporting", baseline=_hashes(paths))
    atomic_json(PENDING, pending)
    return pending


def _finish_export(registry, pending):
    account = registry.get_account(pending["account_id"])
    paths = resolve_account_paths(account["id"])
    if _hashes(paths) != pending["baseline"] or registry.list_conversations(account["id"]):
        raise ValueError("legacy_import_destination_changed")
    state = _container_state()
    backup = LEGACY_BRIDGE / "migration-backups" / pending["backup_id"]
    if state == "running":
        stopped = manage_live({"op": "native_disable"}, container=CONTAINER)
        if stopped.get("nativeDisabled") is not True or stopped.get("nativeQuiesced") is not True:
            raise ValueError("legacy_native_disable_failed")
    else:
        current = _object(LEGACY_DATA / PLUGIN_CONFIG)
        _private_json(LEGACY_DATA / PLUGIN_CONFIG, {**current, "native_enabled": False})
    _clean_status()
    package = backup / "native-export.zip"
    if not package.exists():
        _write_private(package, _export(state))
    _unpack(package.read_bytes(), backup / "export")
    pending["phase"] = "preparing"
    atomic_json(PENDING, pending)
    return pending


def _install(registry, pending):
    account = registry.get_account(pending["account_id"])
    paths = resolve_account_paths(account["id"])
    stage = paths.root / "legacy-import-stage"
    desired = pending["desired"]
    baseline = pending["baseline"]
    current = _hashes(paths)
    for name, digest in current.items():
        if digest not in (baseline.get(name), desired.get(name)):
            raise ValueError("legacy_import_destination_changed")
    for name in baseline:
        if name not in current:
            raise ValueError("legacy_import_destination_changed")
    expected = {(item["kind"], item["peer_id"]): item for item in pending["conversations"]}
    for row in registry.list_conversations(account["id"]):
        item = expected.get((row["kind"], row["peer_id"]))
        if item is None or row["remark"] or not row["registered"] or (row["enabled"] and not item["enabled"]):
            raise ValueError("legacy_import_destination_changed")
    # Resume only the same staged bytes; never replace data edited after a failure.
    for name, digest in desired.items():
        source = stage.joinpath(*PurePosixPath(name).parts)
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError("legacy_import_stage_changed")
        if current.get(name) != digest:
            _write_private(paths.root.joinpath(*PurePosixPath(name).parts), source.read_bytes())
    for item in pending["conversations"]:
        row = registry.register_conversation(account["id"], item["kind"], item["peer_id"])
        registry.update_conversation(account["id"], row["id"], enabled=item["enabled"])
    atomic_json(COMPLETED, {"account_id": account["id"], "self_id": account["self_id"], "completed_at": time.time()})
    PENDING.unlink(missing_ok=True)
    return {"account": account, "imported": True}


def import_legacy_account(registry, confirmed: bool) -> dict:
    if confirmed is not True:
        raise ValueError("legacy_import_confirmation_required")
    if COMPLETED.is_file():
        return {"account": registry.get_account(_object(COMPLETED)["account_id"]), "imported": False}
    with _legacy_lease():
        _clean_status()
        if PENDING.is_file():
            pending = _object(PENDING)
            if pending.get("phase") == "initializing":
                pending = _initialize_destination(registry, pending)
            if pending.get("phase") == "exporting":
                pending = _finish_export(registry, pending)
            elif _object(LEGACY_DATA / PLUGIN_CONFIG).get("native_enabled") is True:
                raise ValueError("legacy_native_reenabled")
            if pending.get("phase") == "preparing":
                pending = _finish_preparation(registry, pending)
            return _install(registry, pending)
        host, original = _object(LEGACY_CONFIG), _object(LEGACY_DATA / PLUGIN_CONFIG)
        self_id, groups, private = _bindings(host, original)
        existing = next((item for item in registry.list_accounts(include_archived=True) if item["self_id"] == self_id), None)
        if existing and resolve_account_paths(existing["id"]).root.exists():
            raise ValueError("legacy_import_account_already_initialized")
        _container_state()
        backup = LEGACY_BRIDGE / "migration-backups" / uuid.uuid4().hex
        backup.mkdir(parents=True, mode=0o700)
        _write_private(backup / "bridge-config.json", LEGACY_CONFIG.read_bytes())
        _write_private(backup / "plugin-config.json", (LEGACY_DATA / PLUGIN_CONFIG).read_bytes())
        env_path = ROOT / "runtime/astrbot.env"
        _write_private(backup / "astrbot.env", env_path.read_bytes() if env_path.is_file() else b"")
        account = registry.register_account(self_id, "导入的微信账号")
        pending = {"account_id": account["id"], "backup_id": backup.name,
                   "phase": "initializing", "created_at": time.time()}
        atomic_json(PENDING, pending)
        pending = _initialize_destination(registry, pending)
        pending = _finish_export(registry, pending)
        return _install(registry, _finish_preparation(registry, pending))
