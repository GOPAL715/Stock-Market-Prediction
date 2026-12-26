"""Compatibility shim; implementation lives in :mod:`backend.web.account`."""

import sys

from backend.web import account as _implementation

sys.modules[__name__] = _implementation

