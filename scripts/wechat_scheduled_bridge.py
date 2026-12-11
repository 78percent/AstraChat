"""Compatibility import; implementation lives in scripts.wechat.native.scheduled_bridge."""
import sys
from scripts.wechat.native import scheduled_bridge as _implementation

sys.modules[__name__] = _implementation
