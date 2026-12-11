"""Compatibility import; implementation lives in console.member_memory."""
import sys
from .console import member_memory as _implementation

sys.modules[__name__] = _implementation
