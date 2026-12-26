"""Compatibility shim; implementation lives in :mod:`backend.web.portfolio`."""

import sys

from backend.web import portfolio as _implementation

sys.modules[__name__] = _implementation

