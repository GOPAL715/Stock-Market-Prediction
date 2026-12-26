"""Compatibility shim; implementation lives in :mod:`backend.web.market`."""

import sys

from backend.web import market as _implementation

sys.modules[__name__] = _implementation

