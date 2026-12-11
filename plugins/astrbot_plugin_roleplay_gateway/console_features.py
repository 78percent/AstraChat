"""Compatibility import; implementation lives in console.features."""
import sys
from .console import features as _implementation

sys.modules[__name__] = _implementation
