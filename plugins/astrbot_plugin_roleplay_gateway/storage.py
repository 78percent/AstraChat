"""Small filesystem primitives shared by the console and its offline replica."""
import json
import os
from pathlib import Path
import tempfile


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as stream:
            temporary = stream.name
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def prune_backups(directory, *, keep=20):
    root = Path(directory)
    if keep < 0 or not root.is_dir():
        return
    entries = []
    for p in root.glob('*.json'):
        try:
            if p.is_file():
                entries.append((p.stat().st_mtime_ns, p.name, p))
        except OSError:
            continue
    entries.sort(reverse=True)
    for _, _, stale in entries[keep:]:
        try:
            stale.unlink()
        except OSError:
            pass

