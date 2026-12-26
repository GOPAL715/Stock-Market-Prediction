"""Compatibility shim; implementation lives in :mod:`backend.oidc`."""

import sys

from backend import oidc as _implementation

sys.modules[__name__] = _implementation

