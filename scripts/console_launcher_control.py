"""Compatibility import; implementation lives in scripts.console.launcher_control."""
import sys
from scripts.console import launcher_control as _implementation

sys.modules[__name__] = _implementation
