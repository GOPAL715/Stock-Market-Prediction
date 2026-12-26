"""Compatibility shim; implementation lives in :mod:`backend.sdk`."""

import sys

from backend import sdk as _implementation

sys.modules[__name__] = _implementation

