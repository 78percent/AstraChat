"""Read-only preflight for the existing desktop WeChat deployment."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
if str(CODE_ROOT) not in sys.path:
    sys.path.insert(0, str(CODE_ROOT))
PLATFORM_ID = "wechat-native-sakura"
GATEWAY_PLUGIN = "astrbot_plugin_roleplay_gateway"
DEEPSEEK_ENV_NAME = "ROLEPLAY_DEEPSEEK_API_KEY"
STREAM_PROVIDER_ID = "deepseek-flash-official"
STREAM_SOURCE_ID = "deepseek-official"
STREAM_MODEL = "deepseek-flash"
ROLEPLAY_MODE = "roleplay_stream"
MAX_PERSONA_BYTES = 2 * 1024 * 1024
# Load the checkout-local validator without depending on the caller's cwd or
# importing any runtime/configuration data. The source module has no side effects.
_base_spec = importlib.util.spec_from_file_location(
    "_roleplay_official_base", Path(__file__).with_name("configure_deepseek.py"))
assert _base_spec and _base_spec.loader
_base_module = importlib.util.module_from_spec(_base_spec)
_base_spec.loader.exec_module(_base_module)
# Keep aligned with configure_deepseek.set_env_value; no general dotenv syntax.
DEEPSEEK_KEY_PATTERN = r"[A-Za-z0-9_-]{16,256}"


def _validate_compose(text: str) -> bool:
    """Validate compose.yaml semantically without locking it to a brittle SHA-256."""
    in_services = False
    service_indent = -1
    in_ports = False
    ports_indent = -1
    found_astrbot = False
    long_port_host_ip: str | None = None
    in_long_port = False

    def _is_loopback_short_port(item: str) -> bool:
        return item.startswith("127.0.0.1:") or item.startswith("[::1]:")

    def _check_long_port() -> bool:
        if in_long_port and long_port_host_ip not in ("127.0.0.1", "::1", "[::1]"):
            return False
        return True

    for raw_line in text.splitlines():
        # Strip inline YAML comments outside quotes.
        cleaned = []
        quote = None
        for ch in raw_line:
            if ch in ('"', "'") and (quote is None or quote == ch):
                quote = None if quote == ch else ch
            elif ch == "#" and quote is None:
                break
            cleaned.append(ch)
        line = "".join(cleaned).rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if indent == 0:
            if not _check_long_port():
                return False
            in_long_port = False
            in_ports = False
            in_services = stripped == "services:"
            service_indent = -1
            continue
        if not in_services:
            continue
        if service_indent == -1 or indent <= service_indent:
            if not _check_long_port():
                return False
            in_long_port = False
            in_ports = False
            if stripped.endswith(":"):
                service_indent = indent
                if stripped == "astrbot:":
                    found_astrbot = True
            continue
        if in_ports and indent <= ports_indent and not stripped.startswith("-"):
            if not _check_long_port():
                return False
            in_long_port = False
            in_ports = False
        if re.match(r"^network_mode\s*:\s*['\"]?host['\"]?$", stripped):
            return False
        ports_match = re.match(r"^ports\s*:(.*)$", stripped)
        if ports_match:
            inline = ports_match.group(1).strip()
            if not inline:
                in_ports = True
                ports_indent = indent
                in_long_port = False
                long_port_host_ip = None
                continue
            # Flow-style inline ports list (e.g. ports: ["127.0.0.1:6185:6185"])
            if not (inline.startswith("[") and inline.endswith("]")):
                return False
            inner = inline[1:-1].strip()
            if inner:
                for raw_item in inner.split(","):
                    item = raw_item.strip().strip("'\"")
                    if not item or not _is_loopback_short_port(item):
                        return False
            continue
        if in_ports:
            if stripped.startswith("-"):
                if not _check_long_port():
                    return False
                item = stripped[1:].strip().strip("'\"")
                if ":" in item and not re.match(r"^[a-z_]+\s*:", item):
                    if not _is_loopback_short_port(item):
                        return False
                    in_long_port = False
                else:
                    in_long_port = True
                    long_port_host_ip = None
                    if item.startswith("host_ip:"):
                        long_port_host_ip = item.split(":", 1)[1].strip().strip("'\"")
            elif in_long_port and stripped.startswith("host_ip:"):
                long_port_host_ip = stripped.split(":", 1)[1].strip().strip("'\"")
    if not _check_long_port():
        return False
    return found_astrbot


class RuntimeCheckError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def require(condition: bool, code: str, message: str) -> None:
    if not condition:
        raise RuntimeCheckError(code, message)


def local_path(root: Path, relative: str, *, directory: bool = False) -> Path:
    try:
        path = (root / relative).resolve(strict=True)
        require(path.is_relative_to(root), "PATH_OUTSIDE_PROJECT", "部署文件或挂载目录越出项目边界。")
        require(path.is_dir() if directory else path.is_file(), "REQUIRED_PATH_INVALID", "缺少所需部署文件或挂载目录。")
        return path
    except (OSError, RuntimeError):
        raise RuntimeCheckError("REQUIRED_PATH_MISSING", "缺少所需部署文件或挂载目录；不自动创建或重置。") from None


def read_json(root: Path, relative: str) -> dict:
    try:
        value = json.loads(local_path(root, relative).read_text("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise RuntimeCheckError("CONFIG_INVALID", "部署 JSON 无法读取或格式错误；原始内容未输出。") from None
    require(isinstance(value, dict), "CONFIG_INVALID", "部署 JSON 必须是对象。")
    return value


def read_env(root: Path, relative: str, expected_key: str, *, allow_deepseek_key: bool = False,
             require_deepseek_key: bool = False) -> str:
    try:
        lines = local_path(root, relative).read_text("utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise RuntimeCheckError("ENV_INVALID", "部署环境文件无法读取；原始内容未输出。") from None
    allowed_keys = {expected_key}
    if allow_deepseek_key:
        allowed_keys.add(DEEPSEEK_ENV_NAME)
    entries = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        require(bool(separator) and key in allowed_keys and key not in entries,
                "ENV_INVALID", "部署环境文件含未知、重复或无效字段。")
        require(bool(value.strip()), "SECRET_MISSING", "部署环境文件缺少必要值；不自动生成。")
        if key == DEEPSEEK_ENV_NAME:
            require(re.fullmatch(DEEPSEEK_KEY_PATTERN, value) is not None,
                    "ENV_INVALID", "可选 DeepSeek 密钥格式无效；原始值未被输出。")
        entries[key] = value
    require(expected_key in entries, "ENV_INVALID", "部署环境文件缺少必要字段。")
    if require_deepseek_key:
        require(DEEPSEEK_ENV_NAME in entries, "STREAM_KEY_REQUIRED", "中性流式模式缺少已配置的模型密钥环境变量。")
    return entries[expected_key]


def validate_stream_provider(root: Path, config: dict, gate: dict) -> None:
    """Validate the configured model route without contacting the provider."""
    from plugins.astrbot_plugin_roleplay_gateway.model_profiles import (
        credential_path, model_id, profile_models, read_credentials, selected,
    )

    require(gate.get("provider_id") == STREAM_PROVIDER_ID,
            "STREAM_PROVIDER_ID_CHANGED", "插件的模型配置标识无效。")
    try:
        profile = selected(gate)
        profile_models(gate)
    except (AttributeError, TypeError, ValueError):
        raise RuntimeCheckError("STREAM_PROVIDER_INVALID", "所选模型配置无效。") from None
    if profile == "kouri":
        data = local_path(root, "runtime/astrbot", directory=True)
        require(credential_path(data).resolve().is_relative_to(data),
                "PATH_OUTSIDE_PROJECT", "模型凭据文件越出部署目录。")
        try:
            has_key = bool(read_credentials(data)["key"])
        except ValueError:
            raise RuntimeCheckError("STREAM_KEY_INVALID", "无法读取所选模型的凭据。") from None
        require(has_key, "STREAM_KEY_REQUIRED", "缺少所选模型的凭据。")
        return

    providers, sources = config.get("provider"), config.get("provider_sources")
    require(isinstance(providers, list) and all(isinstance(item, dict) for item in providers)
            and isinstance(sources, list) and all(isinstance(item, dict) for item in sources),
            "STREAM_PROVIDER_INVALID", "模型与来源配置列表无效。")
    selected_providers = [item for item in providers if item.get("id") == STREAM_PROVIDER_ID]
    selected_sources = [item for item in sources if item.get("id") == STREAM_SOURCE_ID]
    require(len(selected_providers) == 1 and len(selected_sources) == 1,
            "STREAM_PROVIDER_INVALID", "已审查的模型或来源缺失、重复。")
    provider, source = selected_providers[0], selected_sources[0]
    try:
        # The registered model can differ: ModelProfiles applies the selected model at runtime.
        model_id("deepseek", provider.get("model"))
    except ValueError:
        raise RuntimeCheckError("STREAM_PROVIDER_INVALID", "已注册的 DeepSeek 模型名无效。") from None
    require(set(provider) == {"id", "provider_source_id", "enable", "model", "custom_extra_body"}
            and provider.get("provider_source_id") == STREAM_SOURCE_ID
            and provider.get("enable") is True
            and provider.get("custom_extra_body") == {"thinking": {"type": "disabled"}},
            "STREAM_PROVIDER_INVALID", "中性流式模型配置偏离已审查的单路非思考配置。")
    require(set(source) == {"id", "provider", "type", "provider_type", "enable", "key",
                            "api_base", "timeout", "proxy", "custom_headers"}
            and source.get("provider") == "deepseek"
            and source.get("type") == "openai_chat_completion"
            and source.get("provider_type") == "chat_completion"
            and source.get("enable") is True
            and source.get("key") == ["$" + DEEPSEEK_ENV_NAME]
            and type(source.get("timeout")) is int and source["timeout"] == 30
            and source.get("proxy") == "" and source.get("custom_headers") == {},
            "STREAM_SOURCE_INVALID", "中性流式来源配置或认证引用偏离已审查范围。")
    try:
        _base_module.official_base(source.get("api_base"))
    except _base_module.ConfigurationError:
        raise RuntimeCheckError("STREAM_ENDPOINT_INVALID", "中性流式模式必须使用官方 HTTPS 模型接口。") from None
    read_env(root, "runtime/astrbot.env", "ASTRBOT_DASHBOARD_INITIAL_PASSWORD",
             allow_deepseek_key=True, require_deepseek_key=True)


def validate_persona_fields(gate: dict) -> None:
    identity, name = gate.get("persona_id"), gate.get("persona_name")
    filename, digest = gate.get("persona_filename"), gate.get("persona_sha256")
    require(isinstance(identity, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", identity) is not None,
            "PERSONA_ID_INVALID", "角色标识必须为允许的 ASCII 标识。")
    require(isinstance(name, str) and bool(name.strip()) and len(name) <= 100
            and not any(ord(char) < 32 or char in "\u0085\u2028\u2029" for char in name),
            "PERSONA_NAME_INVALID", "角色名称必须非空且不含换行或控制字符。")
    require(isinstance(filename, str) and 0 < len(filename) <= 200
            and filename not in {".", ".."} and filename == Path(filename).name
            and not any(char in filename for char in '/\\:<>"|?*')
            and not any(ord(char) < 32 for char in filename)
            and Path(filename).suffix.lower() in {".txt", ".md", ".json", ".png"}
            and not filename.endswith((" ", ".")),
            "PERSONA_FILENAME_INVALID", "运行人设必须使用受支持扩展名的单个文件名。")
    require(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest) is not None,
            "PERSONA_HASH_INVALID", "运行人设需要明确的小写 SHA256。")


def validate_runtime_persona(root: Path, gate: dict) -> None:
    """Check an explicitly selected runtime copy; never follow source metadata."""
    validate_persona_fields(gate)
    directory = local_path(root, "runtime/roleplay/personas", directory=True)
    path = local_path(root, "runtime/roleplay/personas/" + gate["persona_filename"])
    require(path.parent == directory, "PERSONA_PATH_OUTSIDE_DIRECTORY", "运行人设越出专属目录。")
    try:
        require(path.stat().st_size <= MAX_PERSONA_BYTES, "PERSONA_TOO_LARGE", "运行人设超过 2 MB 限制。")
        with path.open("rb") as stream:
            data = stream.read(MAX_PERSONA_BYTES + 1)
    except OSError:
        raise RuntimeCheckError("PERSONA_UNREADABLE", "无法读取运行人设；正文未输出。") from None
    require(0 < len(data) <= MAX_PERSONA_BYTES, "PERSONA_TOO_LARGE", "运行人设为空或超过 2 MB 限制。")
    require(hashlib.sha256(data).hexdigest() == gate["persona_sha256"],
            "PERSONA_HASH_MISMATCH", "运行人设与已选择的 SHA256 不一致；不会自动接受新版本。")


def confirmed_memory_admins(gate: dict) -> list[str]:
    """Use only explicitly configured personal WeChat administrators."""
    from plugins.astrbot_plugin_roleplay_gateway.gate import native_person_id

    admins = gate.get("native_admin_ids", [])
    require(isinstance(admins, list) and all(native_person_id(value) is not None for value in admins),
            "MEMORY_ADMIN_SOURCE_INVALID", "记忆管理员必须来自个人微信的明确管理员列表。")
    return list(dict.fromkeys(admins))


def check_runtime(root: Path, *, gateway_override: dict | None = None) -> dict:
    """Read the existing host configuration without starting or contacting services."""
    from plugins.astrbot_plugin_roleplay_gateway.gate import ConfigurationError
    from plugins.astrbot_plugin_roleplay_gateway.native_settings import settings_from_config

    root = root.resolve()
    local_path(root, "runtime", directory=True)
    compose = local_path(root, "compose.yaml").read_text("utf-8-sig").replace("\r\n", "\n")
    require(_validate_compose(compose),
            "COMPOSE_NEEDS_REVIEW", "Compose 缺少 astrbot 服务定义或存在非本机回环的端口/网络暴露。")
    for directory in ("runtime/astrbot", "runtime/roleplay", "plugins/astrbot_plugin_roleplay_gateway"):
        local_path(root, directory, directory=True)
    for relative in ("Dockerfile.astrbot", "requirements-runtime.txt"):
        local_path(root, relative)
    read_env(root, "runtime/astrbot.env", "ASTRBOT_DASHBOARD_INITIAL_PASSWORD", allow_deepseek_key=True)
    config = read_json(root, "runtime/astrbot/cmd_config.json")
    dashboard = config.get("dashboard")
    require(isinstance(dashboard, dict) and dashboard.get("enable") is True
            and dashboard.get("host") == "0.0.0.0" and dashboard.get("port") == 6185
            and isinstance(dashboard.get("username"), str) and bool(dashboard["username"].strip()),
            "MANAGEMENT_CONFIG_INVALID", "AstrBot 管理入口配置不一致。")
    provider = config.get("provider_settings")
    require(isinstance(provider, dict) and provider.get("enable") is False,
            "NATIVE_PROVIDER_ENABLED", "须关闭 AstrBot 自身的模型回复。")
    require(config.get("disable_builtin_commands") is True,
            "BUILTIN_COMMANDS_ENABLED", "须关闭 AstrBot 内置指令。")
    require(config.get("plugin_set") in ([], [GATEWAY_PLUGIN]),
            "PLUGIN_BOUNDARY_CHANGED", "插件名单偏离已审查的接线范围。")

    stored = read_json(root, f"runtime/astrbot/config/{GATEWAY_PLUGIN}_config.json")
    gate = stored if gateway_override is None else gateway_override
    require(isinstance(gate, dict) and gate.get("mode", "neutral_receipt")
            in ("neutral_receipt", "neutral_stream", ROLEPLAY_MODE),
            "GATEWAY_MODE_CHANGED", "插件不再是已审查的运行模式。")
    require(gate.get("provider_id", STREAM_PROVIDER_ID) == STREAM_PROVIDER_ID,
            "STREAM_PROVIDER_ID_CHANGED", "流式模式的模型选择偏离已审查配置。")
    uses_persona = gate.get("mode") == ROLEPLAY_MODE
    if uses_persona:
        confirmed_memory_admins(gate)
        validate_persona_fields(gate)
    try:
        settings = settings_from_config(gate)
    except (ConfigurationError, AttributeError, TypeError):
        raise RuntimeCheckError("NATIVE_SETTINGS_INVALID", "已有个人微信配置无效。") from None

    mode, enabled = settings.mode, settings.enabled
    if mode != "neutral_receipt":
        validate_stream_provider(root, config, gate)
    if uses_persona:
        validate_runtime_persona(root, gate)
    profile = mode.replace("_", "-") + ("-enabled" if enabled else "-disabled")
    return {
        "ok": True, "mode": "personal-wechat", "compose_profile": "astrbot-only",
        "runtime_profile": profile, "neutral_runtime_profile": profile,
        "native_configured": bool(settings.bot_self_id), "native_enabled": enabled,
        "runtime_modified": False, "persona_source_read": False,
        "runtime_persona_read": uses_persona,
        "runtime_persona_hash_verified": uses_persona,
        "memory_admin_scope_verified": uses_persona,
        "live_wechat_login_verified": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=CODE_ROOT)
    parser.add_argument("--json", action="store_true", help="只输出脱敏检查结果。")
    args = parser.parse_args(argv)
    try:
        report = check_runtime(args.root)
    except RuntimeCheckError as exc:
        report = {"ok": False, "code": exc.code, "message": str(exc)}
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        report = {"ok": False, "code": "RUNTIME_INVALID", "message": "已有部署配置无法安全核对；原始内容未输出。"}
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    elif report["ok"]:
        print("个人微信部署配置检查通过；未更改配置，也未验证微信登录或真实消息。")
    else:
        print(f"检查失败 [{report['code']}]：{report['message']}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
