"""Shared application extension and cache registry."""

from collections.abc import Callable
from typing import Any

from flask import Flask, current_app

_EXTENSION_KEY = "stock"
_CACHE_KEY = "stock_caches"


def init_extensions(app: Flask, **extensions: Any) -> dict[str, Any]:
    registry: dict[str, Any] = app.extensions.setdefault(_EXTENSION_KEY, {})
    registry.update(extensions)
    app.extensions.setdefault(_CACHE_KEY, {})
    return registry


def get_extension(name: str, default: Any = None) -> Any:
    return current_app.extensions.get(_EXTENSION_KEY, {}).get(name, default)


def get_cache(app: Flask, name: str, factory: Callable[[], Any]) -> Any:
    caches: dict[str, Any] = app.extensions.setdefault(_CACHE_KEY, {})
    if name not in caches:
        caches[name] = factory()
    return caches[name]

