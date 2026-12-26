"""Compatibility shim; implementation lives in :mod:`backend.backtest`."""

import sys

from backend import backtest as _implementation

sys.modules[__name__] = _implementation

