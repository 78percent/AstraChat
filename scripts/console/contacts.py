"""Whitelisted contact API over existing managed and legacy admission stores.

No login detection, native calls, Docker commands or history deletion is performed
here. Managed mutations use the controller's permission/revocation protocol.
Legacy configuration writes require a stopped supervisor and preserve its policy.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
from pathlib import Path
import re
import threading
from urllib.parse import parse_qs

from plugins.astrbot_plugin_roleplay_gateway.gate import native_group_id, native_person_id
from plugins.astrbot_plugin_roleplay_gateway.native_settings import settings_from_config
from scripts.configure_gateway import ConfigurationError, atomic_replace, config_lock, read_optional
from scripts.console_data_bridge import BridgeError
from scripts.console_export_snapshot import CONFIG
from scripts.paths import ROOT
from scripts.wechat.accounts.login_sessions import scan_wechat_contacts
from scripts.wechat.native.bridge_core import BridgeSettings, BridgeError as NativeBridgeError


_FIELDS = {"op", "accountId", "peerId", "kind", "name", "enabled"}
_NATIVE_FIELDS = ("native_allowed_group_ids", "native_allowed_private_ids")


def _account(value):
    if value is None or value == "legacy":
        return None
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{32}", value) is None:
        raise BridgeError("invalid_account_id", 400)
    return value


def _peer(kind, peer):
    if kind not in ("group", "private"):
        raise BridgeError("invalid_conversation_kind", 400)
    validate = native_group_id if kind == "group" else native_person_id
    if validate(peer) is None:
        raise BridgeError("invalid_peer_id", 400)
    return peer


def _name(value):
    if (not isinstance(value, str) or len(value) > 200
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise BridgeError("invalid_contact_name", 400)
    return value.strip()


def _legacy_id(kind, peer):
    return hashlib.sha256(json.dumps(["legacy", "native", kind, peer]).encode()).hexdigest()[:32]


def _managed_row(row):
    # Do not return whole registry rows, account identities or configuration.
    return {"id": row["id"], "peerId": row["peer_id"], "name": row["remark"] or row["source_name"] or row["peer_id"],
            "kind": row["kind"], "enabled": bool(row["registered"] and row["enabled"])}


def _application(contact, application, *, saved=True):
    return {"contact": contact, "application": application, "saved": saved,
            "applied": saved and application == "applied", "pending": saved and application == "applying",
            "restart_required": application == "restart_required"}


class ContactsController:
    def __init__(self, native, offline, launcher, *, root=ROOT):
        self.native, self.offline, self.launcher = native, offline, launcher
        self.root = Path(root).resolve()
        self.lock = threading.RLock()

    def _path(self, relative):
        path = self.root / relative
        if not path.is_absolute() or path.resolve() != path or not path.is_relative_to(self.root):
            raise BridgeError("configuration_path_alias", 409)
        return path

    @staticmethod
    def _read(path, *, optional=False):
        try:
            before = read_optional(path)
            if before is None:
                if optional:
                    return None, {}
                raise BridgeError("legacy_configuration_missing", 409)
            if len(before) > 2 * 1024 * 1024:
                raise ValueError()
            value = json.loads(before.decode("utf-8-sig"))
            if not isinstance(value, dict):
                raise ValueError()
            return before, value
        except (OSError, ValueError, UnicodeError):
            raise BridgeError("invalid_legacy_configuration", 503) from None

    def _legacy(self):
        plugin_path = self._path("runtime/astrbot/" + CONFIG)
        host_path = self._path("config/wechat-native-bridge.local.json")
        # compose.yaml overlays /AstrBot/data/roleplay with runtime/roleplay.
        # Use that authoritative host directory, not the shadow below runtime/astrbot.
        names_path = self._path("runtime/roleplay/conversation-names.json")
        registry_path = self._path("runtime/roleplay/console-contacts.json")
        plugin_before, config = self._read(plugin_path)
        host_before, host = self._read(host_path)
        names_before, names = self._read(names_path, optional=True)
        registry_before, registry = self._read(registry_path, optional=True)
        try:
            plugin = settings_from_config(config)
            bridge = BridgeSettings.parse(host)
            if (config.get("native_self_id") != bridge.expected_self or plugin.platform_id != bridge.platform_id
                    or not hmac.compare_digest(config.get("native_bridge_token", ""), bridge.token)):
                raise ValueError()
            # Disabled registrations must survive framework config normalization.
            # The allowlists remain native-config-owned; this file owns metadata only.
            if registry_before is not None and (set(registry) != {"schema", "contacts"} or registry["schema"] != 1):
                raise ValueError()
            registered = registry.get("contacts", config.get("console_contacts", []))
            if not isinstance(registered, list):
                raise ValueError()
            rows = {}
            for item in registered:
                if not isinstance(item, dict) or set(item) != {"kind", "peerId", "name"}:
                    raise ValueError()
                kind, peer = item["kind"], _peer(item["kind"], item["peerId"])
                if kind == "private" and peer == bridge.expected_self:
                    raise ValueError()
                key = (kind, peer)
                if key in rows:
                    raise ValueError()
                rows[key] = {"id": _legacy_id(kind, peer), "peerId": peer,
                             "kind": kind, "name": _name(item["name"]), "enabled": False}
            plugin_scopes = {"group": set(plugin.allowed_group_ids), "private": set(plugin.allowed_private_ids)}
            host_scopes = {"group": set(bridge.allowed_rooms), "private": set(bridge.private_peers)}
            for kind, plugin_key, host_values in (("group", "native_allowed_group_ids", bridge.allowed_rooms),
                                                  ("private", "native_allowed_private_ids", bridge.private_peers)):
                for peer in dict.fromkeys([*config.get(plugin_key, []), *host_values]):
                    key = (kind, peer)
                    rows.setdefault(key, {"id": _legacy_id(kind, peer), "peerId": peer, "kind": kind, "name": "", "enabled": False})
            for (kind, peer), row in rows.items():
                row["name"] = row["name"] or _name(names.get(peer, "")) or peer
                row["enabled"] = peer in plugin_scopes[kind] and peer in host_scopes[kind]
        except (ValueError, TypeError, KeyError, NativeBridgeError, BridgeError):
            raise BridgeError("invalid_legacy_configuration", 503) from None
        return {"config": config, "host": host, "names": names, "rows": rows,
                "conflict": plugin_scopes != host_scopes,
                "files": [(plugin_path, plugin_before), (host_path, host_before), (names_path, names_before),
                          (registry_path, registry_before)]}

    def _discovered(self, known, self_id):
        # Only use a frozen replica through the existing reader, never live host SQLite.
        try:
            snapshot = self.offline.fetch("/api/live/bootstrap", "")
        except BridgeError:
            return []
        result = {}
        for row in snapshot.get("sessions", []):
            if not isinstance(row, dict) or row.get("channel") != "native":
                continue
            try:
                kind, peer = row.get("kind"), _peer(row.get("kind"), row.get("peerId"))
                if (kind, peer) in known or peer == self_id:
                    continue
                name = row.get("peerLabel") or peer
                name = peer if name.startswith("••••") else _name(name)
                result.setdefault((kind, peer), {"id": _legacy_id(kind, peer), "peerId": peer,
                    "name": name, "kind": kind, "enabled": False})
            except (BridgeError, AttributeError):
                continue
        return list(result.values())

    def get(self, query=""):
        try:
            params = parse_qs(query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            raise BridgeError("invalid_request", 400) from None
        if set(params) - {"accountId", "detect"} or any(len(values) != 1 for values in params.values()):
            raise BridgeError("invalid_request", 400)
        detect_raw = params.get("detect", [None])[0]
        if detect_raw not in (None, "", "0", "1", "true", "false"):
            raise BridgeError("invalid_request", 400)
        detect = detect_raw in ("1", "true")
        account_id = _account(params.get("accountId", [None])[0])
        if account_id is not None:
            detection = None
            if detect:
                account = self.native._account(account_id)
                scanned = scan_wechat_contacts(expected_self=account["self_id"])
                for item in scanned.get("contacts", []):
                    try:
                        self.native.registry.observe(account_id, item["kind"], item["peer_id"], item["name"])
                    except (ValueError, AttributeError):
                        continue
                detection = {"scanned": True, "found": len(scanned.get("contacts", [])), "reason": scanned.get("reason")}
            value = self.native.get(f"/api/native/accounts/{account_id}/conversations")
            result = {"contacts": [_managed_row(row) for row in value["conversations"] if row["registered"]],
                      "discovered": [_managed_row(row) for row in value["conversations"] if not row["registered"]],
                      "application": value["application"]}
            if detection is not None:
                result["detection"] = detection
            return result
        with self.lock:
            value = self._legacy()
            self_id = value["config"]["native_self_id"]
            discovered_map = {(row["kind"], row["peerId"]): row
                              for row in self._discovered(value["rows"], self_id)}
            detection = None
            if detect:
                scanned = scan_wechat_contacts(expected_self=self_id)
                for item in scanned.get("contacts", []):
                    key = (item["kind"], item["peer_id"])
                    if key in value["rows"] or item["peer_id"] == self_id:
                        continue
                    discovered_map.setdefault(key, {
                        "id": _legacy_id(item["kind"], item["peer_id"]),
                        "peerId": item["peer_id"],
                        "name": item["name"],
                        "kind": item["kind"],
                        "enabled": False,
                    })
                detection = {"scanned": True, "found": len(scanned.get("contacts", [])), "reason": scanned.get("reason")}
            result = {"contacts": list(value["rows"].values()),
                      "discovered": list(discovered_map.values()),
                      "application": "configuration_conflict" if value["conflict"] else "saved"}
            if detection is not None:
                result["detection"] = detection
            return result

    def post(self, payload):
        if not isinstance(payload, dict) or set(payload) - _FIELDS or payload.get("op") not in ("register", "update", "remove"):
            raise BridgeError("invalid_request", 400)
        account_id = _account(payload.get("accountId"))
        _peer(payload.get("kind"), payload.get("peerId"))
        if "name" in payload:
            _name(payload["name"])
        if "enabled" in payload and type(payload["enabled"]) is not bool:
            raise BridgeError("invalid_enabled", 400)
        if payload["op"] == "remove" and ("name" in payload or "enabled" in payload):
            raise BridgeError("invalid_request", 400)
        if account_id is not None:
            return self._managed_post(account_id, payload)
        # Same lock order as managed control, followed by legacy supervisor/replica locks.
        with self.native._mutation_lock, self.native.runtime._io_lock, self.launcher.lock, self.lock:
            if not self.offline.work_lock.acquire(False):
                raise BridgeError("reader_busy", 409)
            try:
                with self.offline.lock:
                    return self._legacy_post(payload)
            finally:
                self.offline.work_lock.release()

    def _managed_post(self, account_id, payload):
        with self.native._mutation_lock:
            # Delegate account lifecycle, archive, permission revision and revocation checks.
            try:
                self.native._account(account_id, write=True)
            except ValueError:
                raise BridgeError("account_not_found", 404) from None
            rows = self.native.get(f"/api/native/accounts/{account_id}/conversations")["conversations"]
            current = next((row for row in rows if row["kind"] == payload["kind"] and row["peer_id"] == payload["peerId"]), None)
            base = {"accountId": account_id}
            if payload["op"] == "register":
                if payload.get("enabled") is True:
                    self.native._permission_change_ready(account_id)
                result = self.native.post("/api/native/control", {**base, "op": "register_conversation",
                    "kind": payload["kind"], "peerId": payload["peerId"], "remark": payload.get("name", "")})
                current = result["conversation"]
            elif current is None or not current["registered"]:
                raise BridgeError("contact_not_registered", 404)
            if payload["op"] == "remove":
                result = self.native.post("/api/native/control", {**base, "op": "remove_conversation", "conversationId": current["id"]})
            elif payload["op"] == "update" or "enabled" in payload or "name" in payload:
                fields = {dest: payload[src] for src, dest in (("enabled", "enabled"), ("name", "remark")) if src in payload}
                result = self.native.post("/api/native/control", {**base, "op": "update_conversation", "conversationId": current["id"], **fields})
            return _application(_managed_row(result["conversation"]), result["application"])

    def _legacy_post(self, payload):
        value = self._legacy()
        key = payload["kind"], payload["peerId"]
        current = value["rows"].get(key)
        if key[0] == "private" and key[1] == value["config"]["native_self_id"]:
            raise BridgeError("self_conversation_forbidden", 400)
        if payload["op"] != "register" and current is None:
            raise BridgeError("contact_not_registered", 404)
        if value["conflict"]:
            raise BridgeError("legacy_scope_mismatch", 409)
        state, managed = self.launcher.status(), self.native.runtime.status()
        stopped = (state.get("stage") == "stopped" and not state.get("active") and not state.get("connected")
                   and not state.get("needsCleanup") and managed.get("account_id") is None
                   and managed.get("state") == "stopped" and not self.native.runtime._operation.locked()
                   and not self.offline.online)
        if not stopped:
            # Not queued, not persisted, not hot-applied. A stopped retry is explicit.
            return _application(current, "restart_required", saved=False)
        desired = copy.deepcopy(current) if current else {"id": _legacy_id(*key), "peerId": key[1],
            "kind": key[0], "name": payload.get("name") or key[1], "enabled": False}
        if "name" in payload:
            desired["name"] = _name(payload["name"]) or key[1]
            value["names"][key[1]] = _name(payload["name"])
        if "enabled" in payload:
            desired["enabled"] = payload["enabled"]
        if payload["op"] == "remove":
            value["rows"].pop(key)
            desired["enabled"] = False
        else:
            value["rows"][key] = desired
        config, host = value["config"], value["host"]
        groups = [row["peerId"] for row in value["rows"].values() if row["kind"] == "group" and row["enabled"]]
        private = [row["peerId"] for row in value["rows"].values() if row["kind"] == "private" and row["enabled"]]
        metadata = {"schema": 1, "contacts": [{k:row[k] for k in ("kind", "peerId", "name")}
                                             for row in value["rows"].values()]}
        config.update(native_allowed_group_ids=groups, native_allowed_private_ids=private)
        host.update(allowed_rooms=groups, allowed_room=groups[0] if groups else "",
                    private_peers=private, private_peer=private[0] if private else None)
        try:
            settings_from_config(config)
            BridgeSettings.parse(host)
        except (ValueError, NativeBridgeError):
            raise BridgeError("invalid_legacy_configuration", 409) from None
        files = [(path, before, after) for (path, before), after in zip(value["files"], (config, host, value["names"], metadata))
                 if before is not None or after]
        replica = self.offline.current()
        if replica is not None:
            replica_config = self._path(str((replica / "data" / CONFIG).relative_to(self.root)))
            before, mirror = self._read(replica_config)
            mirror.update({key: copy.deepcopy(config[key]) for key in _NATIVE_FIELDS})
            files.append((replica_config, before, mirror))
            names = self._path(str((replica / "data/roleplay/conversation-names.json").relative_to(self.root)))
            before, _ = self._read(names, optional=True)
            if before is not None or value["names"]:
                files.append((names, before, value["names"]))
        self._persist(files)
        return _application(desired, "saved")

    def _persist(self, files):
        # Guarded paired replacement plus rollback; do not clobber concurrent edits.
        # Uses the shared OS advisory/mandatory lock so crashes never leave a permanent lock.
        lock = self._path("runtime/.configure-gateway.lock")
        try:
            cm = config_lock(lock)
            cm.__enter__()
        except ConfigurationError:
            raise BridgeError("configuration_locked", 409) from None
        replaced = []
        try:
            try:
                encoded = [(path, before, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                           for path, before, value in files]
                for path, before, _ in encoded:
                    self._path(str(path.relative_to(self.root)))
                    if read_optional(path) != before:
                        raise ConfigurationError("configuration_changed_since_plan")
                for path, before, after in encoded:
                    if before != after:
                        self._path(str(path.relative_to(self.root)))
                        atomic_replace(path, after, before)
                        replaced.append((path, before, after))
                for path, _, after in encoded:
                    if read_optional(path) != after:
                        raise ConfigurationError("configuration_changed_since_plan")
            except Exception as exc:
                incomplete = False
                for path, before, after in reversed(replaced):
                    try:
                        self._path(str(path.relative_to(self.root)))
                        if before is None:
                            if read_optional(path) != after:
                                raise ConfigurationError("rollback_target_changed")
                            path.unlink()
                        else:
                            atomic_replace(path, before, after)
                    except Exception:
                        incomplete = True
                code = "contact_save_rollback_incomplete" if incomplete else "contact_save_failed_rolled_back"
                if not replaced and isinstance(exc, ConfigurationError):
                    code = str(exc)
                raise BridgeError(code, 409 if isinstance(exc, ConfigurationError) else 503) from None
        finally:
            cm.__exit__(None, None, None)
