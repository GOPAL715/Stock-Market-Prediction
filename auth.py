"""Compatibility shim; implementation lives in :mod:`backend.auth`."""

import sys

from backend import auth as _implementation

sys.modules[__name__] = _implementation

