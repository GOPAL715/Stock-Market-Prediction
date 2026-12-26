"""Compatibility shim; implementation lives in :mod:`backend.web.runtime_handlers`."""

import sys

from backend.web import runtime_handlers as _implementation

sys.modules[__name__] = _implementation

