"""Compatibility shim; implementation lives in :mod:`backend.nifty_logic`."""

import sys

from backend import nifty_logic as _implementation

sys.modules[__name__] = _implementation

