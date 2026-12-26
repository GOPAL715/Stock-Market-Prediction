"""Compatibility shim; implementation lives in :mod:`backend.market`."""

import sys

from backend import market as _implementation

sys.modules[__name__] = _implementation

