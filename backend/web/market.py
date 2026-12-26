"""Market-data, fundamentals, news, and options route registration."""

from flask import Blueprint

ROUTES = (
    ("/api/stocks", ("GET",), "api_stocks"),
    ("/api/stocks/<symbol>", ("GET",), "api_stock"),
    ("/api/stocks/<symbol>/history", ("GET",), "api_history"),
    ("/api/stocks/<symbol>/fundamentals", ("GET",), "api_fundamentals"),
    ("/api/stocks/<symbol>/financials", ("GET",), "api_financials"),
    ("/api/stocks/<symbol>/financials/refresh", ("POST",), "api_financials_refresh"),
    ("/api/stocks/<symbol>/corporate-actions", ("GET",), "api_corp_actions"),
    ("/api/stocks/<symbol>/corporate-actions/refresh", ("POST",), "api_corp_actions_refresh"),
    ("/api/stocks/<symbol>/quarterly", ("GET",), "api_quarterly"),
    ("/api/stocks/<symbol>/quarterly/refresh", ("POST",), "api_quarterly_refresh"),
    ("/api/stocks/<symbol>/insider", ("GET",), "api_insider"),
    ("/api/stocks/<symbol>/insider/refresh", ("POST",), "api_insider_refresh"),
    ("/api/stocks/<symbol>/holders", ("GET",), "api_holders"),
    ("/api/stocks/<symbol>/holders/refresh", ("POST",), "api_holders_refresh"),
    ("/api/market-flows", ("GET",), "api_market_flows"),
    ("/api/stocks/<symbol>/fundamentals/refresh", ("POST",), "api_fundamentals_refresh"),
    ("/api/fundamentals/refresh", ("POST",), "api_fundamentals_refresh_bulk"),
    ("/api/stocks/<symbol>/earnings", ("GET",), "api_earnings"),
    ("/api/stocks/<symbol>/earnings/refresh", ("POST",), "api_earnings_refresh"),
    ("/api/earnings/refresh", ("POST",), "api_earnings_refresh_bulk"),
    ("/api/stocks/<symbol>/dividend", ("GET",), "api_dividend"),
    ("/api/stocks/<symbol>/dividend/refresh", ("POST",), "api_dividend_refresh"),
    ("/api/dividends/refresh", ("POST",), "api_dividends_refresh_bulk"),
    ("/api/dividends/upcoming", ("GET",), "api_dividends_upcoming"),
    ("/api/indices", ("GET",), "api_indices"),
    ("/api/stocks/<symbol>/news", ("GET",), "api_news"),
    ("/api/stocks/<symbol>/news/refresh", ("POST",), "api_news_refresh"),
    ("/api/stocks/<symbol>/seasonality", ("GET",), "api_seasonality"),
    ("/api/stocks/<symbol>/correlated-peers", ("GET",), "api_correlated_peers"),
    ("/api/stocks/<symbol>/peer-comparison", ("GET",), "api_peer_comparison"),
    ("/api/stocks/<symbol>/segments", ("GET",), "api_stock_segments"),
    ("/api/earnings/upcoming", ("GET",), "api_earnings_upcoming"),
    ("/api/stocks/<symbol>/options", ("GET",), "api_options"),
    ("/api/stocks/<symbol>/options/iv-history", ("GET",), "api_options_iv_history"),
    ("/api/stocks/<symbol>/options/iv-surface", ("GET",), "api_options_iv_surface"),
    ("/api/stocks/<symbol>/options/refresh", ("POST",), "api_options_refresh"),
    ("/api/options/oi-history", ("GET",), "api_options_oi_history"),
    ("/api/options/refresh-all", ("POST",), "api_options_refresh_all"),
    ("/api/market-status", ("GET",), "api_market_status"),
    ("/api/stocks/<symbol>/options/chain", ("GET",), "api_options_chain"),
    ("/api/stocks/<symbol>/options/analytics", ("GET",), "api_options_analytics"),
    ("/api/stocks/<symbol>/options/oi-changes", ("GET",), "api_options_oi_changes"),
    ("/api/oi-alerts", ("GET",), "api_oi_alerts"),
    ("/api/oi-alerts", ("POST",), "api_oi_alert_create"),
    ("/api/oi-alerts/<int:oid>", ("DELETE",), "api_oi_alert_delete"),
    ("/api/stocks/<symbol>/options/chain/refresh", ("POST",), "api_options_chain_refresh"),
    ("/api/indices/<name>/options/chain", ("GET",), "api_index_options_chain"),
    ("/api/indices/<name>/options/chain/refresh", ("POST",), "api_index_options_chain_refresh"),
    ("/api/trending-news", ("GET",), "api_trending_news"),
    ("/api/news/refresh-all", ("POST",), "api_news_refresh_all"),
)


def create_market_blueprint(handlers):
    bp = Blueprint("market", __name__)
    for rule, methods, name in ROUTES:
        handler = handlers[name]

        def endpoint(*args, _handler=handler, **kwargs):
            return _handler(*args, **kwargs)

        endpoint.__name__ = name
        endpoint.__module__ = __name__
        bp.add_url_rule(rule, endpoint=name, view_func=endpoint, methods=list(methods))
    return bp

