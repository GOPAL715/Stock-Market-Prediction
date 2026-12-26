"""Compatibility shim; implementation lives in :mod:`backend.narratives`."""

import sys

from backend import narratives as _implementation

sys.modules[__name__] = _implementation

