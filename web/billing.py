"""Compatibility shim; implementation lives in :mod:`backend.web.billing`."""

import sys

from backend.web import billing as _implementation

sys.modules[__name__] = _implementation

