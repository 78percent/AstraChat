"""Context and member edits delegated to their owning memory services."""
import re

from .identity import console_session_id


async def context_change(admin, payload):
    identifier = payload.get('id')
    if not isinstance(identifier, str) or not re.fullmatch('[a-f0-9]{32}', identifier):
        raise ValueError('invalid_session')
    for channel, service in admin.services():
        if service is None or not hasattr(service, 'memory'):
            continue
        namespace = next((ns for ns in await service.memory.namespaces()
                          if console_session_id(channel, ns.values) == identifier), None)
        if namespace is not None:
            if str(payload.get('action', '')).startswith('member_'):
                return await admin.member_change(service, namespace, payload)
            result = await service.clear_memory(namespace, mutation=lambda: service.memory.console_change(namespace, payload))
            return {'version': f'{result.epoch}:{result.last_sequence}:{result.summary_revision}', 'applied': True}
    raise ValueError('session_not_found')

async def member_change(service, namespace, payload):
    memory = getattr(service, 'member_memory', None)
    if memory is None:
        raise ValueError('member_memory_unavailable')
    snapshot = await service.memory.snapshot(namespace, limit=0)
    version = f'{snapshot.epoch}:{snapshot.last_sequence}:{snapshot.summary_revision}'
    if payload.get('version') != version:
        raise ValueError('revision_conflict')
    action = payload.get('action')
    if action == 'member_settings':
        if type(payload.get('expectedRevision')) is not int:
            raise ValueError('revision_conflict')
        await memory.configure(namespace, enabled=payload.get('enabled'), interval=payload.get('interval'),
                               expected_revision=payload['expectedRevision'])
        learning = getattr(service, 'memory_learning', None)
        if learning is not None:
            await learning.after_turn(namespace)
    else:
        entry = next((entry for entry in await memory.list_entries(namespace) if entry.id == payload.get('entryId')), None)
        if entry is None or type(payload.get('entryRevision')) is not int or entry.revision != payload['entryRevision']:
            raise ValueError('revision_conflict')
        if action == 'member_edit':
            changed = await memory.edit_entry(namespace, entry.id, payload.get('text'), expected_revision=entry.revision)
        elif action == 'member_forget':
            changed = await memory.forget(namespace, entry.owner_id, [entry.id], expected_revisions={entry.id: entry.revision})
        else:
            raise ValueError('invalid_action')
        if not changed:
            raise ValueError('revision_conflict')
    return {'version': version, 'applied': True}
