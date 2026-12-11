"""Persona catalog projection shared by online and offline management."""
import json
import re


def list_personas(data, config):
    catalog = {}
    root = data / 'roleplay/personas'
    # Retain meaningful names for saved cards without putting content in metadata.
    names_path = root / 'console-names.json'
    try:
        names = json.loads(names_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        names = {}
    for path in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
        match = re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9_-]{0,63})-([a-f0-9]{64})\.(txt|md|json|png)', path.name)
        if not match or not path.resolve().is_relative_to(root.resolve()):
            continue
        identity, revision = match[1], match[2]
        active = path.name == config.get('persona_filename')
        name = config['persona_name'] if active else names.get(identity, identity)
        if identity not in catalog or active:
            catalog[identity] = {'id': identity, 'name': name, 'filename': path.name, 'revision': revision, 'active': active}
    return {'personas': sorted(catalog.values(), key=lambda p: not p['active'])}

