"""Query-only search adapters for Kouri, chat completions and structured search."""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .online_lookup import ChatSearchResponse, SearchUnavailable


# The supplied Kouri documentation authorizes this host for search. Do not reuse
# or mutate model_profiles.KOURI_BASE (the existing chat/vision route).
KOURI_SEARCH_URL = "https://api.kourichat.com/v1/chat/completions"
MAX_SEARCH_BODY_BYTES = 2 * 1024 * 1024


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
            if not isinstance(body, dict):
                raise SearchUnavailable("search_invalid_response")
            if body.get("error"):
                raise SearchUnavailable("search_upstream_error")
            content = None
            annotations = []
            citations = []
            choices = body.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                choice = choices[0]
                if choice.get("finish_reason") == "content_filter":
                    raise SearchUnavailable("search_endpoint_refused")
                message = choice.get("message")
                if isinstance(message, dict):
                    role = message.get("role")
                    if role is not None and role != "assistant":
                        raise SearchUnavailable("search_invalid_response")
                    if message.get("refusal"):
                        raise SearchUnavailable("search_endpoint_refused")
                    content = message.get("content")
                    if isinstance(message.get("annotations"), list):
                        annotations.extend(message["annotations"][:20])
                    for field in ('citations', 'search_results'):
                        items = message.get(field)
                        if isinstance(items, list):
                            citations.extend(items[:20])
                elif isinstance(choice.get("text"), str):
                    content = choice.get("text")
                else:
                    raise SearchUnavailable("search_invalid_response")
            elif isinstance(body.get("output_text"), str) or isinstance(body.get("output"), list):
                # Support OpenAI Responses API style search models.
                if isinstance(body.get("output_text"), str):
                    content = body["output_text"]
                else:
                    parts = []
                    for item in body.get("output", [])[:32]:
                        if not isinstance(item, dict):
                            continue
                        for block in item.get("content", [])[:32] if isinstance(item.get("content"), list) else ():
                            if isinstance(block, dict):
                                if isinstance(block.get("text"), str):
                                    parts.append(block["text"])
                                if isinstance(block.get("annotations"), list):
                                    annotations.extend(block["annotations"][:20])
                    content = "\n".join(parts)
            else:
                raise SearchUnavailable("search_invalid_response")
            if isinstance(content, list):
                parts = []
                for part in content[:64]:
                    if isinstance(part, str):
                        parts.append(part)
                    elif isinstance(part, dict) and isinstance(part.get('text'), str):
                        if part.get('type') in (None, 'text', 'output_text'):
                            parts.append(part['text'])
                content = "\n".join(parts)
            if content is not None and not isinstance(content, str):
                raise SearchUnavailable("search_invalid_response")
            # Optional source metadata varies by backend. A malformed optional
            # list must not discard otherwise usable answer text.
            for field in ('citations', 'search_results'):
                items = body.get(field)
                if isinstance(items, list):
                    citations.extend(items[:20])
            return ChatSearchResponse(content or "", tuple(annotations[:20]), tuple(citations[:20]))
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
