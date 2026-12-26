"""Compatibility shim; implementation lives in :mod:`backend.nifty_stream_guard`."""

import sys

from backend import nifty_stream_guard as _implementation

sys.modules[__name__] = _implementation

