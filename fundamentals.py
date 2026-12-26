"""Compatibility shim; implementation lives in :mod:`backend.fundamentals`."""

import sys

from backend import fundamentals as _implementation

sys.modules[__name__] = _implementation

