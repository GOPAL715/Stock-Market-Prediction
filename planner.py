"""Compatibility shim; implementation lives in :mod:`backend.planner`."""

import sys

from backend import planner as _implementation

sys.modules[__name__] = _implementation

