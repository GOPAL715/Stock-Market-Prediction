"""Backtest and strategy JSON route registration."""

from flask import Blueprint

# Backtest handlers share app-factory closures for the configured market,
# Store, and injected execution helpers. The blueprint owns their public URL
# registration while the handlers remain explicitly supplied by create_app.
ROUTES = (
    ("/api/stocks/<symbol>/backtest", ("GET",), "api_backtest"),
    ("/api/stocks/<symbol>/backtest/intraday", ("GET",), "api_backtest_intraday"),
    ("/api/stocks/<symbol>/backtest/save", ("POST",), "api_backtest_save"),
    ("/api/backtests/<int:bid>/export", ("GET",), "api_backtest_export"),
    ("/api/backtests/import", ("POST",), "api_backtest_import"),
    ("/api/strategies/export", ("POST",), "api_strategies_export"),
    ("/api/strategies/import", ("POST",), "api_strategies_import"),
    ("/api/backtests", ("GET",), "api_backtests_list"),
    ("/api/backtests/<int:bid>", ("DELETE",), "api_backtest_delete"),
    ("/api/stocks/<symbol>/backtest/optimize", ("GET",), "api_backtest_optimize"),
    ("/api/stocks/<symbol>/backtest/walkforward", ("GET",), "api_backtest_walkforward"),
    ("/api/backtest/<symbol>/sweep", ("POST",), "api_backtest_sweep"),
)


def create_backtests_blueprint(handlers):
    """Create the backtest blueprint from app-configured route handlers."""
    bp = Blueprint("backtests", __name__)
    for rule, methods, name in ROUTES:
        handler = handlers[name]

        def endpoint(*args, _handler=handler, **kwargs):
            return _handler(*args, **kwargs)

        endpoint.__name__ = name
        endpoint.__module__ = __name__
        bp.add_url_rule(rule, endpoint=name, view_func=endpoint, methods=list(methods))
    return bp

