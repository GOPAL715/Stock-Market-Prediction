"""Compatibility shim; implementation lives in :mod:`backend.providers`."""

import sys

from backend import providers as _implementation

sys.modules[__name__] = _implementation

