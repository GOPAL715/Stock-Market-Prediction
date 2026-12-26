"""Compatibility shim; implementation lives in :mod:`backend.data_provenance`."""

import sys

from backend import data_provenance as _implementation

sys.modules[__name__] = _implementation

