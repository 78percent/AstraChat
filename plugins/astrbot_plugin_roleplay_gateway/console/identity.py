"""Stable public session identifiers; no storage or runtime dependencies."""
import hashlib
import json


def console_session_id(channel, namespace_values):
    value = json.dumps([channel, *namespace_values], ensure_ascii=False)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:32]

