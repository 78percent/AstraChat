"""Compatibility import; implementation lives in console.memory."""
import sys
from .console import memory as _implementation

sys.modules[__name__] = _implementation
