"""Compatibility shim; implementation lives in :mod:`backend.perf`."""

import sys

from backend import perf as _implementation

sys.modules[__name__] = _implementation

