"""Compatibility import; implementation lives in scripts.wechat.voice.bridge."""
import sys
from scripts.wechat.voice import bridge as _implementation

sys.modules[__name__] = _implementation
