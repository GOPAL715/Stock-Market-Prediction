"""Compatibility shim; implementation lives in :mod:`backend.app_runtime`."""

import sys

from backend import app_runtime as _implementation

sys.modules[__name__] = _implementation

