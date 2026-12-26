"""Compatibility shim; implementation lives in :mod:`backend.jobs`."""

import sys

from backend import jobs as _implementation

sys.modules[__name__] = _implementation

