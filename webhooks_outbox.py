"""Compatibility shim; implementation lives in :mod:`backend.webhooks_outbox`."""

import sys

from backend import webhooks_outbox as _implementation

sys.modules[__name__] = _implementation

