"""Compatibility import; implementation lives in scripts.console.offline_admin."""
import sys
from scripts.console import offline_admin as _implementation

sys.modules[__name__] = _implementation
