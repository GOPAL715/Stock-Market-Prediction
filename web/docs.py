"""Compatibility shim; implementation lives in :mod:`backend.web.docs`."""

import sys

from backend.web import docs as _implementation

sys.modules[__name__] = _implementation

