"""Shared application extension and cache registry."""

from flask import Flask, current_app

_EXTENSION_KEY = "stock"
_CACHE_KEY = "stock_caches"


def init_extensions(app: Flask, **extensions):
    registry = app.extensions.setdefault(_EXTENSION_KEY, {})
    registry.update(extensions)
    app.extensions.setdefault(_CACHE_KEY, {})
    return registry


def get_extension(name, default=None):
    return current_app.extensions.get(_EXTENSION_KEY, {}).get(name, default)


def get_cache(app: Flask, name, factory):
    caches = app.extensions.setdefault(_CACHE_KEY, {})
    if name not in caches:
        caches[name] = factory()
    return caches[name]
