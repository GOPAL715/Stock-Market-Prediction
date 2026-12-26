"""Compatibility shim; implementation lives in :mod:`backend.nifty_alerts`."""

import sys

from backend import nifty_alerts as _implementation

sys.modules[__name__] = _implementation

