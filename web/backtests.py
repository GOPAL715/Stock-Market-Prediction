"""Compatibility shim; implementation lives in :mod:`backend.web.backtests`."""

import sys

from backend.web import backtests as _implementation

sys.modules[__name__] = _implementation

