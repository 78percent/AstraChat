"""Public search settings and the separate URL-bound bearer credential."""
import json
import uuid
from pathlib import Path

from ..online_tools import normalize_search_endpoint, validate_search_key
from ..storage import atomic_json


def endpoint_fields(config):
    protocol, url, params = normalize_search_endpoint(
        config.get('console_search_protocol', 'kouri'),
        config.get('console_search_url', ''), config.get('console_search_params', '{}'))
    return {'protocol': protocol, 'url': url, 'params': params}


def apply_endpoint(config, fields):
    if not isinstance(fields, dict) or set(fields) != {'protocol', 'url', 'params'}:
        raise ValueError('invalid_search_endpoint')
    protocol, url, params = normalize_search_endpoint(fields['protocol'], fields['url'], fields['params'])
    config.update(console_search_protocol=protocol, console_search_url=url, console_search_params=params)


def credential_path(data):
    return Path(data) / 'plugin_data/astrbot_plugin_roleplay_gateway/search-credentials.local.json'


def key_status(data, url):
    path = credential_path(data)
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'keyConfigured': False, 'keyRevision': 'initial'}
    if not isinstance(saved, dict) or not isinstance(saved.get('revision'), str):
        raise ValueError('search_credentials_unavailable')
    return {'keyConfigured': saved.get('url') == url and bool(saved.get('key')), 'keyRevision': saved['revision']}


def save_search_key(data, config, payload):
    fields = endpoint_fields(config)
    url = fields['url']
    if fields['protocol'] == 'kouri' or url != payload.get('url'):
        raise ValueError('revision_conflict')
    if key_status(data, url)['keyRevision'] != payload.get('keyRevision'):
        raise ValueError('revision_conflict')
    key = validate_search_key(payload.get('apiKey'))
    revision = uuid.uuid4().hex
    atomic_json(credential_path(data), {'key': key, 'url': url, 'revision': revision})
    return {'keyRevision': revision, 'keyConfigured': bool(key)}
