"""Compatibility shim; implementation lives in :mod:`backend.nifty_sharing`."""

import sys

from backend import nifty_sharing as _implementation

sys.modules[__name__] = _implementation

