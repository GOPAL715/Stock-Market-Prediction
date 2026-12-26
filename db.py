"""Compatibility shim; implementation lives in :mod:`backend.db`."""

import sys

from backend import db as _implementation

sys.modules[__name__] = _implementation

