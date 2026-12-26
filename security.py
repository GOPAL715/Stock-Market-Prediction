"""Compatibility shim; implementation lives in :mod:`backend.security`."""

import sys

from backend import security as _implementation

sys.modules[__name__] = _implementation

