"""Compatibility shim; implementation lives in :mod:`backend.tax`."""

import sys

from backend import tax as _implementation

sys.modules[__name__] = _implementation

