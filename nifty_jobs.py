"""Compatibility shim; implementation lives in :mod:`backend.nifty_jobs`."""

import sys

from backend import nifty_jobs as _implementation

sys.modules[__name__] = _implementation

