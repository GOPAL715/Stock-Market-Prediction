"""Compatibility shim; implementation lives in :mod:`backend.web.helpers`."""

import sys

from backend.web import helpers as _implementation

sys.modules[__name__] = _implementation

