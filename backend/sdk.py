"""Thin Python client SDK for Stock Tracker v1 API (5.8)."""


class StockTrackerClient:
    def __init__(self, base_url="http://localhost:5000", api_key=None, transport=None):
        self.base_url = str(base_url).rstrip("/")
        self.api_key = api_key
        self._transport = transport

    def _request(self, method, path, json_body=None):
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        if self._transport is not None:
            return self._transport(method, url, headers, json_body)
        import requests
        resp = requests.request(method, url, headers=headers, json=json_body, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def health(self):
        return self._request("GET", "/api/v1/health")

    def prediction(self, symbol):
        return self._request("GET", f"/api/v1/stocks/{symbol.upper()}/prediction")

    def stocks(self, query=""):
        from urllib.parse import quote
        path = "/api/v1/stocks" + (f"?q={quote(query)}" if query else "")
        return self._request("GET", path)

    def stock(self, symbol):
        return self._request("GET", f"/api/v1/stocks/{symbol.upper()}")

    def paper_trades(self):
        return self._request("GET", "/api/v1/paper-trades")

    def metrics(self):
        return self._request("GET", "/metrics")

