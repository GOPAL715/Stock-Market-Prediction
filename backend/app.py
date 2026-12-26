"""Stock tracker application entry point."""

import os

from backend.app_runtime import create_app, market_status

__all__ = ["app", "create_app", "market_status"]

_env_mode = os.environ.get("STOCK_MARKET_MODE")
app = create_app(market_mode=_env_mode or "simulated",
                 start_live=bool(_env_mode))


if __name__ == "__main__":
    app = create_app(market_mode=os.environ.get("STOCK_MARKET_MODE", "auto"))
    app.run(host="127.0.0.1", port=5000, debug=False)

