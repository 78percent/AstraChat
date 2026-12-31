"""Apply the same explicit runtime fields on configuration changes and rollback."""
from dataclasses import replace

from ..context_budget import ContextBudget
from ..message_aggregation import AggregationSettings
from ..model_profiles import memory_timeout, reply_limits
from ..online_lookup import LookupSettings
from ..vision import VisionSettings


def apply_runtime(plugin, config, native, persona, *, reset_adapters):
    budget = replace(ContextBudget(), recent_turns=config.get('console_context_limit', 12))
    aggregation = AggregationSettings.from_mapping(config.get('message_aggregation', {}))
    vision = VisionSettings(**config.get('vision', {}))
    limits = reply_limits(config)
    service = plugin.native_service
    replaced_lookup = None
    lookup = LookupSettings.from_mapping(config.get('online_lookup', {}))
    first = None
    if service is not None:
        first = native.reply_pacing.validate_deadlines(
            first=limits.first_receipt_seconds,
            generation=limits.generation_seconds,
            total=limits.total_seconds,
            send_timeout=native.send_timeout_seconds,
        )
    if getattr(plugin, 'lookup_settings', lookup) != lookup:
        if service is not None:
            replaced_lookup = getattr(service, 'lookup', None)
            service.lookup = plugin._make_lookup()
        plugin.lookup_settings = lookup
        if plugin.native_server is not None:
            plugin.native_server.research_enabled = lookup.enabled
    if service is not None:
        if reset_adapters:
            # Pooled adapters retain the provider reference from before the edit.
            service._available.clear()
            if hasattr(service, '_adapters'):
                active = {id(getattr(item, 'adapter', None)) for item in getattr(service, '_attempts', ())}
                service._adapters[:] = [adapter for adapter in service._adapters if id(adapter) in active]
        service.settings = native
        service.persona = persona
        service.context_budget = budget
        service.aggregation = aggregation
        service.limits = replace(limits, first_receipt_seconds=first)
        if getattr(service, 'vision', None) is not None:
            service.vision.settings = vision
        if getattr(service, 'memory_learning', None) is not None:
            service.memory_learning.timeout = memory_timeout(config)
    plugin.native_settings = native
    if plugin.native_server is not None:
        plugin.native_server.settings = native
        plugin.native_server.image_enabled = vision.enabled
    return replaced_lookup

