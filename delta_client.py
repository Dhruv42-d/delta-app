import requests
import time
import hmac
import hashlib
from datetime import datetime
import pytz

BASE_URL = "https://api.india.delta.exchange"
IST = pytz.timezone("Asia/Kolkata")


class DeltaExchangeClient:
    def __init__(self, api_key: str = "", api_secret: str = ""):
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def _sign_headers(self, method: str, path: str, query_string: str = "", payload: str = ""):
        if not self.api_key or not self.api_secret:
            return {}
        timestamp = str(int(time.time()))
        signature_data = method + timestamp + path + query_string + payload
        signature = hmac.new(
            self.api_secret.encode("utf-8"),
            signature_data.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return {
            "api-key": self.api_key,
            "timestamp": timestamp,
            "signature": signature,
        }

    def check_connection(self) -> dict:
        """Verify live connectivity to Delta Exchange India API."""
        try:
            resp = self.session.get(f"{BASE_URL}/v2/assets", timeout=8)
            if resp.status_code == 200:
                return {"ok": True, "message": "Connected to Delta Exchange India Live API"}
            return {"ok": False, "message": f"HTTP {resp.status_code}"}
        except Exception as e:
            return {"ok": False, "message": str(e)}

    def get_all_live_options(self) -> list:
        """Fetch all live call & put option products directly from Delta Exchange."""
        url = f"{BASE_URL}/v2/products"
        params = {
            "contract_types": "call_options,put_options",
            "states": "live",
        }
        resp = self.session.get(url, params=params, timeout=12)
        resp.raise_for_status()
        data = resp.json()
        return data.get("result", [])

    def get_option_underlyings_and_expiries(self) -> dict:
        """
        Returns structured dictionary:
        {
            "BTC": {
                "contract_value": 0.001,
                "expiries": [
                    {"iso": "2026-11-23T12:00:00Z", "ts": 1795435200, "label": "23 Nov 2026 05:30 PM IST"}
                ]
            }, ...
        }
        """
        products = self.get_all_live_options()
        now_ts = int(time.time())
        catalog = {}

        for p in products:
            underlying = p.get("underlying_asset", {}).get("symbol")
            settlement_time = p.get("settlement_time")
            if not underlying or not settlement_time:
                continue

            # Parse ISO timestamp from Delta API
            dt_utc = datetime.fromisoformat(settlement_time.replace("Z", "+00:00"))
            exp_ts = int(dt_utc.timestamp())
            if exp_ts <= now_ts:
                continue

            dt_ist = dt_utc.astimezone(IST)
            exp_label = dt_ist.strftime("%d %b %Y %I:%M %p IST")
            c_val = float(p.get("contract_value", 0.001))

            if underlying not in catalog:
                catalog[underlying] = {
                    "contract_value": c_val,
                    "expiries_map": {},
                }
            catalog[underlying]["expiries_map"][exp_ts] = {
                "iso": settlement_time,
                "ts": exp_ts,
                "label": exp_label,
            }

        # Sort expiries chronologically for each coin
        for coin in catalog:
            sorted_exps = sorted(catalog[coin]["expiries_map"].values(), key=lambda x: x["ts"])
            catalog[coin]["expiries"] = sorted_exps
            del catalog[coin]["expiries_map"]

        return dict(sorted(catalog.items()))

    def get_tickers_by_underlying(self, underlying: str, expiry_date_ddmmyyyy: str = None) -> list:
        """Fetch live option tickers (mark price, spot, IV, OI, Greeks, bid/ask) for a coin."""
        url = f"{BASE_URL}/v2/tickers"
        params = {
            "contract_types": "call_options,put_options",
            "underlying_asset_symbols": underlying,
        }
        if expiry_date_ddmmyyyy:
            params["expiry_date"] = expiry_date_ddmmyyyy

        resp = self.session.get(url, params=params, timeout=12)
        resp.raise_for_status()
        return resp.json().get("result", [])

    def get_ticker_by_symbol(self, symbol: str) -> dict:
        """Fetch real-time ticker for a specific option contract symbol."""
        url = f"{BASE_URL}/v2/tickers/{symbol}"
        resp = self.session.get(url, timeout=8)
        resp.raise_for_status()
        return resp.json().get("result", {})

    def get_all_spot_tickers(self) -> list:
        """Fetch live spot/perpetual tickers for ALL coins on Delta Exchange India."""
        url = f"{BASE_URL}/v2/tickers"
        params = {"contract_types": "perpetual_futures,spot"}
        try:
            resp = self.session.get(url, params=params, timeout=12)
            resp.raise_for_status()
            return resp.json().get("result", [])
        except Exception:
            return []

    def get_all_products(self) -> list:
        """Fetch all live products (perpetual + spot) for market scanner."""
        url = f"{BASE_URL}/v2/products"
        params = {"contract_types": "perpetual_futures,spot", "states": "live"}
        try:
            resp = self.session.get(url, params=params, timeout=12)
            resp.raise_for_status()
            return resp.json().get("result", [])
        except Exception:
            return []

    def get_ohlc_24h(self, symbol: str) -> dict:
        """Fetch 24h OHLC stats for a symbol."""
        end_ts   = int(time.time())
        start_ts = end_ts - 86400
        url = f"{BASE_URL}/v2/history/candles"
        params = {"symbol": symbol, "resolution": "1h", "start": start_ts, "end": end_ts}
        try:
            resp = self.session.get(url, params=params, timeout=8)
            resp.raise_for_status()
            candles = resp.json().get("result", [])
            if not candles:
                return {}
            opens  = [c["open"]  for c in candles]
            closes = [c["close"] for c in candles]
            highs  = [c["high"]  for c in candles]
            lows   = [c["low"]   for c in candles]
            vols   = [c.get("volume", 0) for c in candles]
            return {
                "open_24h":   opens[0],
                "close_24h":  closes[-1],
                "high_24h":   max(highs),
                "low_24h":    min(lows),
                "volume_24h": sum(vols),
            }
        except Exception:
            return {}

    def get_candles(self, symbol: str, resolution: str = "5m", hours_back: int = 24) -> list:
        """Fetch real historical/intraday OHLC candles for any option symbol or underlying."""
        end_ts   = int(time.time())
        start_ts = end_ts - (hours_back * 3600)
        url = f"{BASE_URL}/v2/history/candles"
        params = {
            "symbol":     symbol,
            "resolution": resolution,
            "start":      start_ts,
            "end":        end_ts,
        }
        resp = self.session.get(url, params=params, timeout=10)
        resp.raise_for_status()
        return resp.json().get("result", [])