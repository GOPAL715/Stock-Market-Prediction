"""Compatibility shim; implementation lives in :mod:`backend.workspaces`."""

import sys

from backend import workspaces as _implementation

sys.modules[__name__] = _implementation

