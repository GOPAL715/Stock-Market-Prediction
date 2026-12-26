"""Compatibility shim; implementation lives in :mod:`backend.nifty_evaluation`."""

import sys

from backend import nifty_evaluation as _implementation

sys.modules[__name__] = _implementation

