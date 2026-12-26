"""Compatibility shim; implementation lives in :mod:`backend.web.oauth`."""

import sys

from backend.web import oauth as _implementation

sys.modules[__name__] = _implementation

