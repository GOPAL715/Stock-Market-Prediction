"""Data-provider plugin interface + two reference plugins (6.1)."""


class DataProvider:
    name = "base"

    def fetch_quote(self, symbol):
        raise NotImplementedError

    def fetch_history(self, symbol, days=30):
        raise NotImplementedError


class SimulatedProvider(DataProvider):
    name = "simulated"

    def fetch_quote(self, symbol):
        return {"symbol": symbol.upper(), "price": 100.0, "provider": self.name}

    def fetch_history(self, symbol, days=30):
        return [(f"2026-01-{i+1:02d}", 100.0 + i * 0.1) for i in range(min(days, 28))]


class StaticFixtureProvider(DataProvider):
    name = "fixture"

    def __init__(self, quotes=None):
        self._quotes = dict(quotes or {})

    def fetch_quote(self, symbol):
        s = symbol.upper()
        return {"symbol": s, "price": float(self._quotes.get(s, 50.0)), "provider": self.name}

    def fetch_history(self, symbol, days=30):
        p = self.fetch_quote(symbol)["price"]
        return [("2026-01-01", p)]
