"""Compatibility shim; implementation lives in :mod:`backend.web.brokers`."""

import sys

from backend.web import brokers as _implementation

sys.modules[__name__] = _implementation

