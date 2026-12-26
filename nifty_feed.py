"""Compatibility shim; implementation lives in :mod:`backend.nifty_feed`."""

import sys

from backend import nifty_feed as _implementation

sys.modules[__name__] = _implementation

