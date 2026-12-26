"""Compatibility shim; implementation lives in :mod:`backend.audit_chain`."""

import sys

from backend import audit_chain as _implementation

sys.modules[__name__] = _implementation

