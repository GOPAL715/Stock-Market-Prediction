"""Compatibility shim; implementation lives in :mod:`backend.brokerdata`."""

import sys

from backend import brokerdata as _implementation

sys.modules[__name__] = _implementation

