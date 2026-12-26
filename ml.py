"""Compatibility shim; implementation lives in :mod:`backend.ml`."""

import sys

from backend import ml as _implementation

sys.modules[__name__] = _implementation

