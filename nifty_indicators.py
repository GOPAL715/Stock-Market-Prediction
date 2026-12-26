"""Compatibility shim; implementation lives in :mod:`backend.nifty_indicators`."""

import sys

from backend import nifty_indicators as _implementation

sys.modules[__name__] = _implementation

