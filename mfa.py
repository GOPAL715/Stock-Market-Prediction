"""Compatibility shim; implementation lives in :mod:`backend.mfa`."""

import sys

from backend import mfa as _implementation

sys.modules[__name__] = _implementation

