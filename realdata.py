"""Compatibility shim; implementation lives in :mod:`backend.realdata`."""

import sys

from backend import realdata as _implementation

sys.modules[__name__] = _implementation

