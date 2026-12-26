"""Compatibility shim; implementation lives in :mod:`backend.seasonality`."""

import sys

from backend import seasonality as _implementation

sys.modules[__name__] = _implementation

