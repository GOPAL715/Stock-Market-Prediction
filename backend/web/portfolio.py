"""Portfolio, paper-trading, sharing, stress, and tax route registration."""

from flask import Blueprint

# These handlers intentionally remain app-factory closures because they share
# the configured Store, MarketEngine, caches, and injected test transports.
# The blueprint owns the public route registration and receives those handlers
# explicitly, keeping the route surface independent of app.py's URL decorators.
ROUTES = (
    ("/api/portfolio", ("GET",), "api_portfolio"),
    ("/api/portfolio/forecast", ("GET",), "api_portfolio_forecast"),
    ("/api/portfolio/drift", ("GET",), "api_portfolio_drift"),
    ("/api/portfolio/rebalance.csv", ("GET",), "report_rebalance"),
    ("/api/portfolio/sector-allocation", ("GET",), "api_sector_allocation"),
    ("/api/portfolio/risk", ("GET",), "api_portfolio_risk"),
    ("/api/paper-trades/risk", ("GET",), "api_paper_trades_risk"),
    ("/api/portfolio/tax-buckets", ("GET",), "api_tax_buckets"),
    ("/api/portfolio/rebalance-backtest", ("GET",), "api_portfolio_rebalance_backtest"),
    ("/api/portfolio/backtest", ("GET",), "api_portfolio_backtest"),
    ("/api/portfolio/health", ("GET",), "api_portfolio_health"),
    ("/api/portfolio/dividend-income", ("GET",), "api_dividend_income"),
    ("/api/portfolio/diversification", ("GET",), "api_portfolio_diversification"),
    ("/api/portfolio/backtest/optimize", ("GET",), "api_portfolio_backtest_optimize"),
    ("/api/portfolio/optimize", ("GET",), "api_portfolio_optimize"),
    ("/api/portfolio", ("POST",), "api_holding_add"),
    ("/api/portfolio/<symbol>", ("DELETE",), "api_holding_remove"),
    ("/api/reports/portfolio.csv", ("GET",), "report_portfolio"),
    ("/api/share", ("POST",), "api_share_create"),
    ("/api/share", ("GET",), "api_share_list"),
    ("/share/<token>", ("GET",), "public_share_view"),
    ("/api/share/<token_id>", ("DELETE",), "api_share_revoke"),
    ("/api/portfolio/import-csv", ("POST",), "api_portfolio_import_csv"),
    ("/api/paper-trades", ("GET",), "api_paper_trades"),
    ("/api/paper-trades/tax", ("GET",), "api_paper_tax"),
    ("/api/paper-trades/stress", ("GET",), "api_paper_stress"),
    ("/api/paper-trades", ("POST",), "api_paper_trade_add"),
    ("/api/paper-trades/from-backtest", ("POST",), "api_paper_from_backtest"),
    ("/api/paper-trades/<int:tid>", ("DELETE",), "api_paper_trade_delete"),
)


def create_portfolio_blueprint(handlers):
    """Create the portfolio blueprint from app-configured route handlers."""
    bp = Blueprint("portfolio", __name__)
    for rule, methods, name in ROUTES:
        handler = handlers[name]

        def endpoint(*args, _handler=handler, **kwargs):
            return _handler(*args, **kwargs)

        endpoint.__name__ = name
        endpoint.__module__ = __name__
        bp.add_url_rule(rule, endpoint=name, view_func=endpoint, methods=list(methods))
    return bp

