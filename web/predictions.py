"""Compatibility shim; implementation lives in :mod:`backend.web.predictions`."""

import sys

from backend.web import predictions as _implementation

sys.modules[__name__] = _implementation

