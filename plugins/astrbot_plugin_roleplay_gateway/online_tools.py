"""Query-only search adapters for Kouri, chat completions and structured search."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from .online_lookup import ChatSearchResponse, SearchUnavailable


class NativeSearchUnavailable(RuntimeError):
    """Static reason only; native response/error bodies must not escape."""


def _load_native_search(context):
    try:
        import astrbot
        from astrbot.core.tools.web_search_tools import DeepSeekWebSearchTool
        if astrbot.__version__ != "4.29.1":
            raise ValueError
        manager = context.get_llm_tool_manager()
        tool = manager.get_builtin_tool(DeepSeekWebSearchTool)
        if type(tool) is not DeepSeekWebSearchTool or tool.name != "web_search_deepseek":
            raise ValueError
        return tool
    except Exception:
        raise NativeSearchUnavailable("native_search_contract_unavailable") from None


def _credential(provider) -> str:
    try:
        url = urlsplit(str(provider.client.base_url))
        key = provider.client.api_key
        config = provider.provider_config
        valid = (config.get("provider") == "deepseek"
                 and config.get("type") == "openai_chat_completion"
                 and url.scheme == "https" and url.hostname == "api.deepseek.com"
                 and url.port in (None, 443) and url.path in ("", "/", "/v1", "/v1/")
                 and not url.username and not url.password and not url.query and not url.fragment
                 and isinstance(key, str) and 16 <= len(key) <= 512
                 and not key.startswith("$") and all(c.isascii() and c.isprintable() and not c.isspace() for c in key))
    except Exception:
        valid = False
    if not valid:
        raise NativeSearchUnavailable("native_search_provider_unavailable")
    return key


class _ConfigView:
    __slots__ = ("_key",)

    def __init__(self, key):
        self._key = key

    def get_config(self, *, umo):
        if umo != "roleplay:lookup:isolated":
            raise NativeSearchUnavailable("native_search_context_invalid")
        # Return only the settings read by the reviewed native search tool.
        return {"provider_settings": {"web_search": True, "websearch_provider": "deepseek",
                                      "websearch_deepseek_key": [self._key]}}


class NativeDeepSeekSearch:
    def __init__(self, context, provider, *, max_sources=3):
        if type(max_sources) is not int or not 1 <= max_sources <= 3:
            raise ValueError("invalid_search_source_count")
        _credential(provider)
        self._provider = provider
        self._tool = _load_native_search(context)
        self.max_sources = max_sources

    async def __call__(self, query: str) -> list[dict]:
        if (not isinstance(query, str) or not query.strip() or not 1 <= len(query) <= 128
                or "\0" in query):
            raise NativeSearchUnavailable("native_search_query_invalid")
        key = _credential(self._provider)
        tool_context = SimpleNamespace(context=SimpleNamespace(
            event=SimpleNamespace(unified_msg_origin="roleplay:lookup:isolated"),
            context=_ConfigView(key),
        ))
        try:
            # Exactly one upstream call; the caller owns the overall deadline.
            encoded = await self._tool.call(tool_context, query=query,
                                            count=self.max_sources, need_content=False)
            if not isinstance(encoded, str) or len(encoded) > 262144:
                raise ValueError
            data = json.loads(encoded)
            if not isinstance(data, dict) or set(data) != {"results"} or not isinstance(data["results"], list):
                raise ValueError
            if len(data["results"]) > self.max_sources:
                raise ValueError
            results = []
            for item in data["results"]:
                if not isinstance(item, dict):
                    raise ValueError
                row = {field: item.get(field, "") for field in ("title", "url", "snippet", "index")}
                if any(not isinstance(value, str) for value in row.values()):
                    raise ValueError
                if len(row["url"]) > 4096 or len(row["index"]) > 128:
                    raise ValueError
                row["title"] = row["title"][:300]
                row["snippet"] = row["snippet"][:6000]
                results.append(row)
            return results
        except asyncio.CancelledError:
            raise
        except Exception:
            raise NativeSearchUnavailable("native_search_failed") from None


# The supplied Kouri documentation authorizes this host for search. Do not reuse
# or mutate model_profiles.KOURI_BASE (the existing chat/vision route).
KOURI_SEARCH_URL = "https://api.kourichat.com/v1/chat/completions"
MAX_SEARCH_BODY_BYTES = 256 * 1024


def validate_search_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{0,512}', value):
        raise ValueError('search_key_invalid')
    return value


def normalize_search_endpoint(protocol, url, params):
    """Validate the public settings shared by the desktop console and runtime."""
    if protocol not in ('kouri', 'chat', 'http'):
        raise ValueError('search_protocol_invalid')
    if not isinstance(url, str):
        raise ValueError('search_url_invalid')
    url = url.strip()
    if url or protocol != 'kouri':
        try:
            parsed = urlsplit(url)
            local_http = parsed.scheme == 'http' and parsed.hostname in {
                'localhost', '127.0.0.1', '::1', 'host.docker.internal'}
            if ((parsed.scheme != 'https' and not local_http) or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.query or parsed.fragment or '\\' in url
                    or len(url) > 2048 or any(c.isspace() or not c.isprintable() for c in url)):
                raise ValueError
            _ = parsed.port
        except ValueError:
            raise ValueError('search_url_invalid') from None
    try:
        if isinstance(params, str):
            if len(params) > 8192:
                raise ValueError
            params = json.loads(params)
        if not isinstance(params, dict) or params.keys() & {'model', 'messages', 'query', 'stream'}:
            raise ValueError
        encoded = json.dumps(params, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        if (len(encoded) > 8192 or re.search(
                r'"(?:api[_-]?key|authorization|bearer|password|secret|(?:access[_-]?)?token|credentials?)"\s*:',
                encoded, re.I)):
            raise ValueError
    except (TypeError, ValueError, RecursionError):
        raise ValueError('search_params_invalid') from None
    return protocol, url, encoded


@dataclass(frozen=True)
class _PreparedSearch:
    model: str
    key: str = field(repr=False)
    revision: str
    timeout_seconds: float
    url: str = KOURI_SEARCH_URL
    protocol: str = 'kouri'
    params: str = '{}'

    @property
    def cache_scope(self):
        # No key in the cache key. A call uses this exact model/revision snapshot.
        if self.protocol == 'kouri':
            return (self.model, self.revision)
        return (self.protocol, self.url, self.params, self.model, self.revision)

    async def __call__(self, query: str):
        if (not isinstance(query, str) or not query.strip() or not 1 <= len(query) <= 2000
                or "\0" in query):
            raise SearchUnavailable("search_query_invalid")
        try:
            import aiohttp
            payload = json.loads(self.params)
            if self.protocol == 'http':
                payload["query"] = query
            else:
                payload.update(model=self.model, stream=False, messages=[
                    {"role": "system", "content": (
                        "你是联网检索服务。分辨来信中的背景和实际要查询的对象、时间、条件及所需信息，"
                        "按真实查询所得直接给出事实。重要事实放在最前，每条用一个独立短句，保留名称、日期、数值与单位。"
                        "有来源时附来源；找不到或对象不明确时具体说明，不扮演聊天角色、不编造。")},
                    {"role": "user", "content": query},
                ])
            headers = {"Accept": "application/json"}
            if self.key:
                headers["Authorization"] = "Bearer " + self.key
            # Keep credentials on the configured URL. The lookup owns the total deadline.
            async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=self.timeout_seconds),
                    trust_env=False) as session:
                async with session.post(self.url, json=payload, headers=headers,
                                        allow_redirects=False) as response:
                    if response.status in (401, 403):
                        raise SearchUnavailable("search_authentication_failed")
                    if response.status == 429:
                        raise SearchUnavailable("search_rate_limited")
                    if response.status in (408, 504):
                        raise SearchUnavailable("search_timeout")
                    if response.status != 200:
                        raise SearchUnavailable("search_http_error")
                    length = response.headers.get("Content-Length")
                    if length and (not str(length).isdigit() or int(length) > MAX_SEARCH_BODY_BYTES):
                        raise SearchUnavailable("search_response_too_large")
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        raw.extend(chunk)
                        if len(raw) > MAX_SEARCH_BODY_BYTES:
                            raise SearchUnavailable("search_response_too_large")
                    try:
                        body = json.loads(bytes(raw))
                    except (ValueError, UnicodeError, RecursionError):
                        raise SearchUnavailable("search_invalid_response") from None
            if self.protocol == 'http':
                if isinstance(body, dict):
                    if body.get("status") in ("denied", "refused"):
                        raise SearchUnavailable("search_endpoint_refused")
                    if body.get("error"):
                        raise SearchUnavailable("search_upstream_error")
                return body
            choices = body.get("choices") if isinstance(body, dict) else None
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise SearchUnavailable("search_invalid_response")
            message = choices[0].get("message")
            if not isinstance(message, dict) or message.get("role") != "assistant":
                raise SearchUnavailable("search_invalid_response")
            if message.get("refusal") or choices[0].get("finish_reason") == "content_filter":
                raise SearchUnavailable("search_endpoint_refused")
            content = message.get("content")
            annotations = message.get("annotations")
            if isinstance(content, list):
                content = "\n".join(part['text'] for part in content[:64]
                                    if isinstance(part, dict) and part.get('type') in ('text', 'output_text')
                                    and isinstance(part.get('text'), str))
            if content is not None and not isinstance(content, str):
                raise SearchUnavailable("search_invalid_response")
            # Optional source metadata varies by backend. A malformed optional
            # list must not discard otherwise usable answer text.
            citations = []
            for container in (message, body):
                for field in ('citations', 'search_results'):
                    items = container.get(field)
                    if isinstance(items, list):
                        citations.extend(items[:20])
            return ChatSearchResponse(content or "", tuple(annotations[:20]) if isinstance(annotations, list) else (),
                                      tuple(citations))
        except asyncio.CancelledError:
            raise
        except SearchUnavailable:
            raise
        except TimeoutError:
            raise SearchUnavailable("search_timeout") from None
        except Exception:
            # Never expose a response body, bearer key or client exception text.
            raise SearchUnavailable("search_failed") from None


class ConfiguredSearch:
    def __init__(self, data, model, *, timeout_seconds, config=None):
        # No credential/model checks on construction: missing search setup must
        # not prevent bot startup or independent weather/GitHub lookups.
        self.data, self.model = Path(data), model
        self.timeout_seconds = timeout_seconds
        self.config = config

    def prepare(self):
        """Read one scoped configuration snapshot at an actual search request."""
        from .model_profiles import read_credentials
        try:
            config = self.config() if self.config is not None else {}
            protocol, url, params = normalize_search_endpoint(
                config.get("console_search_protocol", "kouri"), config.get("console_search_url", ""),
                config.get("console_search_params", "{}"))
        except ValueError as error:
            raise SearchUnavailable(str(error)) from None
        try:
            model = self.model() if protocol != 'http' else ''
        except Exception:
            raise SearchUnavailable("search_model_unavailable") from None
        if (not isinstance(model, str) or len(model) > 160
                or any(ord(character) < 32 for character in model)):
            raise SearchUnavailable("search_model_invalid")
        model = model.strip()
        if protocol != 'http' and not model:
            raise SearchUnavailable("search_model_required")
        if protocol != 'kouri':
            from .model_profiles import credential_path
            path = credential_path(self.data).with_name('search-credentials.local.json')
            key, revision = '', 'initial'
            try:
                if path.is_file():
                    record = json.loads(path.read_text(encoding='utf-8'))
                    if record['url'] == url:
                        key = validate_search_key(record['key'])
                        revision = record['revision']
                        if not isinstance(revision, str):
                            raise ValueError
            except (KeyError, TypeError, ValueError, OSError, RecursionError):
                raise SearchUnavailable('search_custom_credentials_unavailable') from None
            return _PreparedSearch(model, key, revision, self.timeout_seconds, url, protocol, params)
        try:
            credentials = read_credentials(self.data)
        except (ValueError, OSError, UnicodeError, RecursionError):
            raise SearchUnavailable("search_credentials_unavailable") from None
        if not credentials["key"]:
            raise SearchUnavailable("search_key_required")
        return _PreparedSearch(model, credentials["key"], credentials["revision"], self.timeout_seconds)

    async def __call__(self, query: str):
        return await self.prepare()(query)


KouriChatSearch = ConfiguredSearch


def create_lookup_service(data, raw_settings, *, search_model, config=None):
    from .online_lookup import LookupSettings, OnlineLookupService
    settings = LookupSettings.from_mapping(raw_settings)
    if not settings.enabled:
        return None
    return OnlineLookupService(settings, search=ConfiguredSearch(
        data, search_model, timeout_seconds=settings.search_timeout_seconds, config=config))
