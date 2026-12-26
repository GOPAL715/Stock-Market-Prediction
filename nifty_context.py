"""Compatibility shim; implementation lives in :mod:`backend.nifty_context`."""

import sys

from backend import nifty_context as _implementation

sys.modules[__name__] = _implementation

