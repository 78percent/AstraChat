"""Run inside the writer container; export consistent SQLite backups, never WAL files."""
from __future__ import annotations

import io
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import zipfile

PLUGIN = 'plugin_data/astrbot_plugin_roleplay_gateway'
CONFIG = 'config/astrbot_plugin_roleplay_gateway_config.json'
NATIVE_STORE = 'native/memory.sqlite3'
MAX_EXPORT = 64 * 1024 * 1024


def export_snapshot(data):
    data = Path(data).resolve()
    config = (data / CONFIG).read_bytes()
    features = data / PLUGIN / 'console-features.json'
    feature_bytes = features.read_bytes() if features.exists() else None
    files = {CONFIG: config}
    # The offline editor only needs provider metadata, not the AstrBot API keys.
    providers = json.loads((data / 'cmd_config.json').read_text('utf-8-sig')).get('provider', [])
    files['cmd_config.json'] = json.dumps({'provider': [
        {k: p.get(k) for k in ('id', 'model', 'enable')} for p in providers if isinstance(p, dict)
    ]}).encode()
    if feature_bytes is not None:
        files[PLUGIN + '/console-features.json'] = feature_bytes
    paths = list((data / 'roleplay/personas').glob('*'))
    paths += list((data / 'roleplay').glob('conversation-names.json'))
    paths += list((data / PLUGIN).glob('model-credentials.local.json'))
    paths += list((data / PLUGIN).glob('search-credentials.local.json'))
    for relative in (NATIVE_STORE, NATIVE_STORE + '.members.sqlite3'):
        source = data / PLUGIN / relative
        paths += list((source.parent / 'console-backups').glob('*.json'))
        if not source.exists():
            continue
        with tempfile.TemporaryDirectory(prefix='console-export-') as temp:
            target = Path(temp) / 'snapshot.sqlite3'
            with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as reader:
                with closing(sqlite3.connect(target)) as writer:
                    reader.backup(writer)
            files[PLUGIN + '/' + relative] = target.read_bytes()
    for path in paths:
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(data):
            if path.stat().st_size > MAX_EXPORT:
                raise ValueError('source_too_large')
            files[path.relative_to(data).as_posix()] = path.read_bytes()
    if (data / CONFIG).read_bytes() != config or (features.read_bytes() if features.exists() else None) != feature_bytes:
        raise ValueError('snapshot_changed')
    if sum(map(len, files.values())) > MAX_EXPORT or len(files) > 10000:
        raise ValueError('source_too_large')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    return output.getvalue()


if __name__ == '__main__':
    import sys
    try:
        sys.stdout.buffer.write(export_snapshot(Path('/AstrBot/data')))
    except Exception:
        sys.exit(1)
