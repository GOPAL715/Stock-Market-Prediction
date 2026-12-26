"""Compatibility shim; implementation lives in :mod:`backend.tracking`."""

import sys

from backend import tracking as _implementation

sys.modules[__name__] = _implementation

