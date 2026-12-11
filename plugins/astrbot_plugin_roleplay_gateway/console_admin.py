"""Compatibility import; implementation lives in console.admin."""
import sys
from .console import admin as _implementation

sys.modules[__name__] = _implementation
