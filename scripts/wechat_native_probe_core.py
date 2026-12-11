"""Compatibility import; implementation lives in scripts.wechat.native.probe_core."""
import sys
from scripts.wechat.native import probe_core as _implementation

sys.modules[__name__] = _implementation
