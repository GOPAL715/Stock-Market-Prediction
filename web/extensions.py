"""Compatibility shim; implementation lives in :mod:`backend.web.extensions`."""

import sys

from backend.web import extensions as _implementation

sys.modules[__name__] = _implementation

