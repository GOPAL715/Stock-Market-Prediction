"""Compatibility shim; implementation lives in :mod:`backend.web.feed`."""

import sys

from backend.web import feed as _implementation

sys.modules[__name__] = _implementation

