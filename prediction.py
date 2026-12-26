"""Compatibility shim; implementation lives in :mod:`backend.prediction`."""

import sys

from backend import prediction as _implementation

sys.modules[__name__] = _implementation

