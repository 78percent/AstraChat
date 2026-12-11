"""Shared validation for live and offline conversation feature settings."""
from dataclasses import asdict
from .message_aggregation import AggregationSettings
from .vision import VisionSettings


def feature_settings(config):
    try:
        aggregation = AggregationSettings.from_mapping(config.get('message_aggregation', {}))
        vision = config.get('vision', {})
        if not isinstance(vision, dict) or set(vision) - {'enabled', 'model'}:
            raise ValueError('invalid_vision_settings')
        return {'aggregation': asdict(aggregation), 'vision': asdict(VisionSettings(**vision))}
    except TypeError:
        raise ValueError('invalid_conversation_settings') from None
