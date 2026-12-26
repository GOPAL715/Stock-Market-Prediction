"""Compatibility entry point for the backend package.

The Flask application is implemented in :mod:`backend.app`.
"""

import os

from backend.app import app, create_app, market_status

__all__ = ["app", "create_app", "market_status"]

if __name__ == "__main__":
    app = create_app(market_mode=os.environ.get("STOCK_MARKET_MODE", "auto"))
    app.run(host="127.0.0.1", port=5000, debug=False)

