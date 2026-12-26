"""Compatibility shim; implementation lives in :mod:`backend.alerts`."""

import sys

from backend import alerts as _implementation

sys.modules[__name__] = _implementation

