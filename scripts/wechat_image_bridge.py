"""Compatibility import; implementation lives in scripts.wechat.native.image_bridge."""
import sys
from scripts.wechat.native import image_bridge as _implementation

sys.modules[__name__] = _implementation
