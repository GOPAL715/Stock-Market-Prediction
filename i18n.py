"""Compatibility shim; implementation lives in :mod:`backend.i18n`."""

import sys

from backend import i18n as _implementation

sys.modules[__name__] = _implementation

