"""Compatibility shim; implementation lives in :mod:`backend.api_quotas`."""

import sys

from backend import api_quotas as _implementation

sys.modules[__name__] = _implementation

