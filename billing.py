"""Compatibility shim; implementation lives in :mod:`backend.billing`."""

import sys

from backend import billing as _implementation

sys.modules[__name__] = _implementation

