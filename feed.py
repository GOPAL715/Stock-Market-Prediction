"""Compatibility shim; implementation lives in :mod:`backend.feed`."""

import sys

from backend import feed as _implementation

sys.modules[__name__] = _implementation

