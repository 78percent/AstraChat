"""Compatibility import; implementation lives in scripts.wechat.voice.runtime."""
import sys
from scripts.wechat.voice import runtime as _implementation

sys.modules[__name__] = _implementation
