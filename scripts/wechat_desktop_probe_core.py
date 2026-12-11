"""Compatibility import; implementation lives in scripts.wechat.desktop.probe_core."""
import sys
from scripts.wechat.desktop import probe_core as _implementation

sys.modules[__name__] = _implementation
