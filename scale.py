"""Compatibility shim; implementation lives in :mod:`backend.scale`."""

import sys

from backend import scale as _implementation

sys.modules[__name__] = _implementation

