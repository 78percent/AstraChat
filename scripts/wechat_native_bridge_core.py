"""Compatibility import; implementation lives in scripts.wechat.native.bridge_core."""
import sys
from scripts.wechat.native import bridge_core as _implementation

sys.modules[__name__] = _implementation
