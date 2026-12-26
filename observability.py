"""Compatibility shim; implementation lives in :mod:`backend.observability`."""

import sys

from backend import observability as _implementation

sys.modules[__name__] = _implementation

