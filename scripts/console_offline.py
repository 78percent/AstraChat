"""Compatibility import; implementation lives in scripts.console.offline."""
import sys
from scripts.console import offline as _implementation

sys.modules[__name__] = _implementation
