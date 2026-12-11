"""First-use native account configuration, without old snapshots or network calls."""
from __future__ import annotations

import hashlib
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import uuid

from plugins.astrbot_plugin_roleplay_gateway.model_profiles import (
    DEFAULTS, DEEPSEEK_ID, credential_path, model_id, profile_models,
    profile_name, read_credentials, selected, validate_key,
)
from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from plugins.astrbot_plugin_roleplay_gateway.reply_pacing import ReplyPacing
from plugins.astrbot_plugin_roleplay_gateway.console.admin import config_version
from scripts.configure_deepseek import ENV_NAME, SOURCE_ID, set_env_value, upsert
from .paths import AccountPaths

PLUGIN_CONFIG = Path("config/astrbot_plugin_roleplay_gateway_config.json")
PLATFORM = "wechat-native-sakura"
BRIDGE_URL = "ws://127.0.0.1:6208/wechat-native/ws"
UPSTREAM_COMMIT = "9530174ca1e90496f2fa34e05f71fb36783b2f98"
_LOCK = threading.RLock()
_PERSONA = "你是一位友善、可靠的对话助手。使用自然、清晰的中文回答，尊重对方的表达，遇到不确定的信息如实说明。\n"


def _read(path: Path) -> dict:
    value = json.loads(path.read_text("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("invalid_account_configuration")
    return value


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            os.chmod(temporary, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _private_json(path: Path, value: dict) -> None:
    _write_private(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _framework_configuration() -> dict:
    # The desktop bridge is handled by the plugin and requires no framework platform adapter.
    return {
        "config_version": 5, "admins_id": [], "platform": [],
        "platform_settings": {
            "unique_session": False, "enable_id_white_list": True, "id_whitelist": [],
            "id_whitelist_log": False, "wl_ignore_admin_on_group": False,
            "wl_ignore_admin_on_friend": False, "ignore_bot_self_message": True,
            "ignore_at_all": True, "empty_mention_waiting": False,
            "empty_mention_waiting_need_reply": False, "segmented_reply": {"enable": False},
        },
        "provider_sources": [], "provider": [],
        "provider_settings": {
            "enable": False, "streaming_response": True,
            "unsupported_streaming_strategy": "realtime_segmenting",
            "datetime_system_prompt": False, "web_search": False,
            "computer_use_runtime": "none", "proactive_capability": {"add_cron_tools": False},
        },
        "provider_ltm_settings": {"group_icl_enable": False, "group_message_history_enable": False,
                                  "active_reply": {"enable": False}},
        "provider_stt_settings": {"enable": False}, "provider_tts_settings": {"enable": False},
        "dashboard": {"enable": True, "host": "0.0.0.0", "port": 6185, "username": "astrbot"},
        "wake_prefix": ["/"], "plugin_set": [], "disable_builtin_commands": True,
        "disable_metrics": True, "timezone": "Asia/Shanghai", "log_level": "WARNING",
    }


def _plugin_configuration(account: dict, token: str, digest: str) -> dict:
    return {
        "native_enabled": False, "native_platform_id": PLATFORM,
        "native_account_id": account["id"], "native_session_id": "",
        "native_self_id": account["self_id"], "native_allowed_group_ids": [],
        "native_allowed_private_ids": [], "native_admin_ids": [],
        "native_bridge_token": token,
        "native_reply_probability": 1.0, "native_voice_enabled": False,
        "native_group_voice_ai_wake": False,
        "mode": "roleplay_stream", "provider_id": DEEPSEEK_ID,
        "persona_id": "default_assistant", "persona_name": "对话助手",
        "persona_filename": f"default_assistant-{digest}.txt", "persona_sha256": digest,
        "console_profile": "deepseek", "console_model": DEFAULTS["deepseek"],
        "console_profiles": {key: {"model": value} for key, value in DEFAULTS.items()},
        "console_context_limit": 12, "console_search_model": "", "console_image_model": "",
        "reply_pacing": asdict(ReplyPacing()), "send_timeout_seconds": 8.0,
        "online_lookup": {"enabled": False}, "vision": {"enabled": False, "model": ""},
        "message_aggregation": {"enabled": False},
    }


def initialize_account(account: dict, paths: AccountPaths) -> None:
    if account["id"] != paths.account_id:
        raise ValueError("account_path_mismatch")
    with _LOCK:
        for directory in (paths.bridge, paths.astrbot, paths.offline,
                          paths.astrbot / "plugin_data/astrbot_plugin_roleplay_gateway/native",
                          paths.astrbot / "roleplay/personas"):
            directory.mkdir(parents=True, exist_ok=True)
        plugin_path = paths.astrbot / PLUGIN_CONFIG
        existing = _read(plugin_path) if plugin_path.exists() else None
        token = existing["native_bridge_token"] if existing else secrets.token_hex(32)
        persona_body = _PERSONA.encode("utf-8")
        persona_digest = hashlib.sha256(persona_body).hexdigest()
        persona = paths.astrbot / "roleplay/personas" / f"default_assistant-{persona_digest}.txt"
        if not persona.exists():
            _write_private(persona, persona_body)
        if not (paths.astrbot / "cmd_config.json").exists():
            atomic_json(paths.astrbot / "cmd_config.json", _framework_configuration())
        if existing is None:
            _private_json(plugin_path, _plugin_configuration(account, token,
                          hashlib.sha256(persona.read_bytes()).hexdigest()))
        if not paths.model_env.exists():
            password = secrets.token_urlsafe(24) + "Aa1!"
            _write_private(paths.model_env,
                           f"ASTRBOT_DASHBOARD_INITIAL_PASSWORD={password}\n".encode("utf-8"))
        if not credential_path(paths.astrbot).exists():
            _private_json(credential_path(paths.astrbot), {"revision": uuid.uuid4().hex, "key": ""})
        if not paths.config.exists():
            _private_json(paths.config, {
                "enabled": False, "expected_self": account["self_id"], "allowed_room": "",
                "private_peer": None, "allowed_rooms": [], "private_peers": [], "token": token,
                "platform_id": PLATFORM, "url": BRIDGE_URL, "upstream_commit": UPSTREAM_COMMIT,
                "account_id": account["id"], "session_id": "", "image_enabled": False,
            })
        if not paths.permissions.exists():
            atomic_json(paths.permissions, {"account_id": account["id"], "session_id": "",
                        "revision": uuid.uuid4().hex, "groups": [], "private_ids": []})


def _deepseek_key(paths: AccountPaths) -> str:
    if not paths.model_env.exists():
        return ""
    for line in paths.model_env.read_text("utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == ENV_NAME:
            return value.strip()
    return ""


def public_configuration(paths: AccountPaths) -> dict:
    # safe_config explicitly enumerates public fields; never return plugin config.
    from scripts.console_container_snapshot import safe_config
    with _LOCK:
        plugin = _read(paths.astrbot / PLUGIN_CONFIG)
        result = safe_config(paths.astrbot, plugin)
        result["configVersion"] = config_version(plugin)
        deepseek_key = _deepseek_key(paths)
        kouri_key = read_credentials(paths.astrbot)["key"]
        profile = selected(plugin)
        key = deepseek_key if profile == "deepseek" else kouri_key
        result["modelProfiles"]["deepseek"] = {
            "baseUrl": "https://api.deepseek.com/v1", "keyConfigured": bool(deepseek_key),
            "maskedKey": "••••" + deepseek_key[-4:] if deepseek_key else "",
        }
        result.update(accountId=paths.account_id, profile=profile, model=profile_models(plugin)[profile],
                      keyConfigured=bool(key), maskedKey="••••" + key[-4:] if key else "",
                      configured=bool(key), personaConfigured=bool(plugin.get("persona_sha256")),
                      models=result["modelProfiles"]["models"],
                      deepseek=result["modelProfiles"]["deepseek"], kouri=result["modelProfiles"]["kouri"])
        return result


def save_model_settings(paths: AccountPaths, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("invalid_model_settings")
    with _LOCK:
        plugin_path = paths.astrbot / PLUGIN_CONFIG
        plugin = _read(plugin_path)
        if "configVersion" in payload and payload["configVersion"] != config_version(plugin):
            raise ValueError("revision_conflict")
        profile = profile_name(payload.get("profile", selected(plugin)))
        model = model_id(profile, payload.get("model") or profile_models(plugin)[profile])
        supplied = payload.get("apiKey", payload.get("api_key"))
        if supplied is not None and not isinstance(supplied, str):
            raise ValueError("invalid_model_key")
        key = supplied.strip() if isinstance(supplied, str) else ""
        framework_path = paths.astrbot / "cmd_config.json"
        framework = _read(framework_path)
        if profile == "deepseek":
            if key:
                # Reuse only the pure constructor, never make_plan/evidence validation.
                updated_env = set_env_value(paths.model_env.read_bytes(), key)
                _write_private(paths.model_env, updated_env)
            if not _deepseek_key(paths):
                raise ValueError("model_key_required")
            source = {"id": SOURCE_ID, "provider": "deepseek", "type": "openai_chat_completion",
                      "provider_type": "chat_completion", "enable": True, "key": ["$" + ENV_NAME],
                      "api_base": "https://api.deepseek.com/v1", "timeout": 30,
                      "proxy": "", "custom_headers": {}}
            provider = {"id": DEEPSEEK_ID, "provider_source_id": SOURCE_ID, "enable": True,
                        "model": model, "custom_extra_body": {"thinking": {"type": "disabled"}}}
            framework["provider_sources"] = upsert(framework.get("provider_sources", []), source)
            framework["provider"] = upsert(framework.get("provider", []), provider)
        else:
            if key:
                validate_key(key)
                _private_json(credential_path(paths.astrbot), {"revision": uuid.uuid4().hex, "key": key})
            if not read_credentials(paths.astrbot)["key"]:
                raise ValueError("model_key_required")
        framework.setdefault("provider_settings", {})["enable"] = False
        models = profile_models(plugin)
        models[profile] = model
        plugin.update(console_profile=profile, console_model=model,
                      console_profiles={key: {"model": value} for key, value in models.items()})
        atomic_json(framework_path, framework)
        _private_json(plugin_path, plugin)
        return public_configuration(paths)


def ensure_startable(paths: AccountPaths) -> None:
    """Static prerequisites for the selected route; never probes either provider."""
    from plugins.astrbot_plugin_roleplay_gateway.persona import load_persona
    with _LOCK:
        plugin = _read(paths.astrbot / PLUGIN_CONFIG)
        profile = selected(plugin)
        model = profile_models(plugin)[profile]
        if profile == "deepseek":
            if not _deepseek_key(paths):
                raise ValueError("model_key_required")
            framework = _read(paths.astrbot / "cmd_config.json")
            provider = next((entry for entry in framework.get("provider", [])
                             if entry.get("id") == DEEPSEEK_ID and entry.get("enable") is True), None)
            source = next((entry for entry in framework.get("provider_sources", [])
                           if entry.get("id") == SOURCE_ID and entry.get("enable") is True), None)
            if (provider is None
                    or provider.get("provider_source_id") != SOURCE_ID or source is None
                    or source.get("key") != ["$" + ENV_NAME]
                    or source.get("api_base") not in ("https://api.deepseek.com", "https://api.deepseek.com/v1")):
                raise ValueError("model_provider_required")
        elif not read_credentials(paths.astrbot)["key"]:
            raise ValueError("model_key_required")
        filename = plugin.get("persona_filename", "")
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ValueError("invalid_persona_path")
        persona = load_persona(paths.astrbot / "roleplay/personas" / filename,
                               persona_id=plugin.get("persona_id"), name=plugin.get("persona_name"))
        if persona.revision != plugin.get("persona_sha256"):
            raise ValueError("persona_revision_mismatch")
        if plugin.get("vision", {}).get("enabled") is True:
            model_id("kouri", plugin["vision"].get("model"))
            if not read_credentials(paths.astrbot)["key"]:
                raise ValueError("vision_model_key_required")


def write_bridge_configuration(account: dict, paths: AccountPaths, allowed: dict, session_id: str) -> dict:
    if account["id"] != paths.account_id:
        raise ValueError("account_path_mismatch")
    if not isinstance(session_id, str) or re.fullmatch(r"[0-9a-f]{32}", session_id) is None:
        raise ValueError("invalid_native_session_id")
    groups, private = list(allowed["groups"]), list(allowed["private_ids"])
    with _LOCK:
        plugin_path = paths.astrbot / PLUGIN_CONFIG
        plugin = _read(plugin_path)
        current = _read(paths.config)
        revision = uuid.uuid4().hex
        config = {**current, "enabled": True, "expected_self": account["self_id"],
                  "account_id": account["id"], "session_id": session_id,
                  "allowed_room": groups[0] if groups else "", "private_peer": private[0] if private else None,
                  "allowed_rooms": groups, "private_peers": private,
                  "token": plugin["native_bridge_token"], "platform_id": PLATFORM, "url": BRIDGE_URL,
                  "image_enabled": plugin.get("vision", {}).get("enabled") is True,
                  "permission_revision": revision}
        plugin.update(native_enabled=True, native_account_id=account["id"], native_session_id=session_id,
                      native_self_id=account["self_id"], native_allowed_group_ids=groups,
                      native_allowed_private_ids=private, native_permission_revision=revision)
        # Host permissions are written first: disabling must close host dispatch
        # before a container/plugin reload can admit further work.
        atomic_json(paths.permissions, {"account_id": account["id"], "session_id": session_id,
                    "revision": revision, "groups": groups, "private_ids": private})
        _private_json(paths.config, config)
        _private_json(plugin_path, plugin)
        return config
