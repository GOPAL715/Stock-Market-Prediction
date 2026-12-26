"""Compatibility shim; implementation lives in :mod:`backend.nifty_workflow`."""

import sys

from backend import nifty_workflow as _implementation

sys.modules[__name__] = _implementation

