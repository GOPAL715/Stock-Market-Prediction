"""Compatibility shim; implementation lives in :mod:`backend.warehouse`."""

import sys

from backend import warehouse as _implementation

sys.modules[__name__] = _implementation

