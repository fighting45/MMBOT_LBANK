"""
LBank API Client — EXBT/USDT Market Maker Bot (V3 + V2 Fallback)

Supports:
  - V3 OpenAPI (default): https://openapi.lbank.com
    JSON bodies, ex-* headers, nanosecond timestamp, 6-line HMAC-SHA256 signing.
  - V2 REST API (fallback via API_VERSION = "v2" in config.py): https://api.lbkex.com
    Form-encoded bodies, MD5 -> HMAC-SHA256 signing.

Select via config.API_VERSION ("v3" or "v2") and config.CATEGORY ("spot").
All public methods return identical normalized shapes across V2 and V3 so
market_maker, budget_manager, candle_bot, volume_bot, reference_engine, and
dashboard_app work unchanged.
"""

import hmac
import hashlib
import json
import time
import uuid
import secrets
import requests
import logging
from urllib.parse import urlencode
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

BASE_URL_V3 = "https://openapi.lbank.com"
BASE_URL_V2 = "https://api.lbkex.com"
BASE_URL = BASE_URL_V3


class LBankAPIError(Exception):
    def __init__(self, code, message: Optional[str] = None):
        if message is None:
            message = str(code)
            code = -1
        self.code = code
        self.message = message
        super().__init__(f"LBank API Error {code}: {message}")


def _config_default(name: str, default: Any) -> Any:
    try:
        import config as _cfg
        return getattr(_cfg, name, default)
    except Exception:
        return default


class LBankClient:
    def __init__(
        self,
        api_key: str,
        secret_key: str,
        use_rsa: bool = False,
        category: Optional[str] = None,
        api_version: Optional[str] = None,
    ):
        self.api_key = api_key
        self.secret_key = secret_key
        self.use_rsa = use_rsa
        self.category = str(
            category if category is not None else _config_default("CATEGORY", "spot")
        )
        self.api_version = str(
            api_version if api_version is not None else _config_default("API_VERSION", "v3")
        ).strip().lower()

        if self.api_version not in ("v2", "v3"):
            raise ValueError(f"Unsupported API_VERSION '{self.api_version}'. Expected 'v3' or 'v2'.")

        if use_rsa:
            raise NotImplementedError(
                "RSA signing not implemented; set USE_RSA=False to use HmacSHA256."
            )

        self.base_url = BASE_URL_V3 if self.api_version == "v3" else BASE_URL_V2
        self.session = requests.Session()
        if self.api_version == "v3":
            self.session.headers.update({"User-Agent": "EXBT-MM-Bot/3.0"})
        else:
            self.session.headers.update({
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "EXBT-MM-Bot/1.0",
            })

    # ─── Signature (V3) ───────────────────────────────────────────────────────

    @staticmethod
    def _now_ns() -> str:
        return str(time.time_ns())  # 19-digit nanosecond timestamp

    @staticmethod
    def _nonce() -> str:
        return secrets.token_hex(16)  # 32-char random hex

    def _signature(self, payload: str) -> str:
        return hmac.new(
            self.secret_key.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()  # lowercase hex, 64 chars

    def _auth_headers(
        self,
        method: str,
        path: str,
        query: str = "",
        body_hash: str = "",
    ) -> Dict[str, str]:
        ts, nonce = self._now_ns(), self._nonce()
        payload = "\n".join([method, path, query, body_hash, ts, nonce])
        return {
            "ex-api-key": self.api_key,
            "ex-timestamp": ts,
            "ex-nonce": nonce,
            "ex-signature": self._signature(payload),
            "ex-client-type": "API",
        }

    # ─── Signature (V2) ───────────────────────────────────────────────────────

    def _sign_v2(self, params: dict) -> str:
        sorted_params = sorted(params.items())
        query_string = urlencode(sorted_params)
        md5_hash = hashlib.md5(query_string.encode()).hexdigest().upper()
        return hmac.new(
            self.secret_key.encode(),
            md5_hash.encode(),
            hashlib.sha256,
        ).hexdigest()

    def _build_params_v2(self, extra: dict) -> dict:
        if self.use_rsa:
            raise NotImplementedError("RSA signing is not implemented; use an HmacSHA256 API key.")
        params = {
            "api_key": self.api_key,
            "signature_method": "HmacSHA256",
            "timestamp": str(int(time.time() * 1000)),
            "echostr": uuid.uuid4().hex,
        }
        params.update(extra)
        params["sign"] = self._sign_v2(params)
        return params

    # ─── Transport ────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_v3(resp: requests.Response) -> dict:
        resp.raise_for_status()
        data = resp.json()
        code = data.get("code")
        if code not in (200, "200", 0, None):
            raise LBankAPIError(code, data.get("message", "Unknown"))
        return data

    def _get(self, path: str, params: dict = None, signed: bool = False) -> dict:
        params = params or {}
        if self.api_version == "v3":
            query = urlencode(sorted(params.items()))
            headers = (
                self._auth_headers("GET", path, query=query, body_hash="")
                if signed
                else {}
            )
            try:
                resp = self.session.get(
                    self.base_url + path,
                    params=params,
                    headers=headers,
                    timeout=10,
                )
                return self._parse_v3(resp)
            except requests.RequestException as e:
                logger.error(f"GET {path} failed: {e}")
                raise

        # V2 GET with transient retry
        url = self.base_url + path
        for attempt in range(1, 4):
            try:
                resp = self.session.get(url, params=params, timeout=10)
                resp.raise_for_status()
                data = resp.json()
                if str(data.get("result", "true")).lower() == "false":
                    raise LBankAPIError(data.get("error_code", -1), data.get("msg", "Unknown"))
                return data
            except requests.RequestException as e:
                logger.warning(f"⚠️ LBank ticker timeout/error ({path}) — retry {attempt}/3: {e}")
                if attempt == 3:
                    logger.error("⚠️ Fresh price unavailable — trading cycle skipped safely.")
                    raise
                time.sleep(2 * attempt)

    def _post(self, path: str, body: dict = None, signed: bool = True) -> dict:
        body = body or {}
        if self.api_version == "v3":
            # Serialize ONCE; the exact same bytes are hashed and sent (V3 requirement).
            raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if signed:
                body_hash = hashlib.sha256(raw).hexdigest()
                headers.update(
                    self._auth_headers("POST", path, query="", body_hash=body_hash)
                )
            try:
                resp = self.session.post(
                    self.base_url + path,
                    data=raw,
                    headers=headers,
                    timeout=10,
                )
                return self._parse_v3(resp)
            except requests.RequestException as e:
                logger.error(f"POST {path} failed: {e}")
                raise

        # V2 POST
        url = self.base_url + path
        params = self._build_params_v2(body)
        headers = {
            name: params.pop(name)
            for name in ("timestamp", "signature_method", "echostr")
        }
        try:
            resp = self.session.post(url, data=params, headers=headers, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if str(data.get("result", "true")).lower() == "false":
                raise LBankAPIError(data.get("error_code", -1), data.get("msg", "Unknown"))
            return data
        except requests.RequestException as e:
            logger.error(f"POST {path} failed: {e}")
            raise

    # ─── Market Data ──────────────────────────────────────────────────────────

    def get_ticker(self, symbol: str) -> dict:
        """
        Get current price ticker.
        Normalized to V2-compatible shape:
          {"symbol": symbol, "ticker": {"latest", "high", "low", "vol", "turnover", "change"}}
        """
        if self.api_version == "v3":
            data = self._post(
                "/api/v3/market/tickers",
                {"category": self.category, "symbols": [symbol]},
                signed=True,
            )
            lst = data.get("data", {}).get("list", [])
            if not lst:
                raise LBankAPIError(-1, f"No ticker for {symbol}")
            t = lst[0]
            latest = float(t.get("lastPrice") or t.get("latest") or 0.0)
            high = float(t.get("highestPrice24") or t.get("highPrice24h") or t.get("highPrice") or t.get("high24h") or t.get("high") or 0.0)
            low = float(t.get("lowestPrice24") or t.get("lowPrice24h") or t.get("lowPrice") or t.get("low24h") or t.get("low") or 0.0)
            vol = float(t.get("volume24") or t.get("volume24h") or t.get("vol24h") or t.get("volume") or t.get("vol") or 0.0)
            turnover = float(t.get("turnover24") or t.get("turnover24h") or t.get("turnover") or 0.0)
            change = float(t.get("price24hPcnt") or t.get("change24h") or t.get("change") or 0.0)
            return {
                "symbol": symbol,
                "ticker": {
                    "latest": latest,
                    "high": high,
                    "low": low,
                    "vol": vol,
                    "turnover": turnover,
                    "change": change,
                },
                "raw": t,
            }

        data = self._get("/v2/ticker.do", {"symbol": symbol})
        return data["data"][0] if isinstance(data.get("data"), list) else data["data"]

    def get_orderbook(self, symbol: str, size: int = 20) -> dict:
        """Order book depth normalized to {'bids': [[price, qty], ...], 'asks': [[price, qty], ...]}."""
        if self.api_version == "v3":
            data = self._post(
                "/api/v3/market/depth",
                {"category": self.category, "symbol": symbol, "depth": size},
                signed=True,
            )
            d = data.get("data", {})
            return {
                "bids": [[float(b["price"]), float(b["quantity"])] for b in d.get("bids", [])],
                "asks": [[float(a["price"]), float(a["quantity"])] for a in d.get("asks", [])],
                "lastPrice": float(d["lastPrice"]) if d.get("lastPrice") else None,
            }

        data = self._get("/v2/depth.do", {"symbol": symbol, "size": size})
        return data.get("data", data)

    def get_mid_price(self, symbol: str) -> float:
        """Mid price from top of book."""
        ob = self.get_orderbook(symbol, size=5)
        best_bid = float(ob["bids"][0][0])
        best_ask = float(ob["asks"][0][0])
        mid = (best_bid + best_ask) / 2
        logger.debug(f"Mid price: {mid:.8f} | Bid: {best_bid} | Ask: {best_ask}")
        return mid

    def get_last_price(self, symbol: str) -> float:
        """Last traded price."""
        ticker = self.get_ticker(symbol)
        return float(ticker["ticker"]["latest"])

    # ─── Account (Private) ────────────────────────────────────────────────────

    def get_balances(self) -> dict:
        """
        Get all account balances in unified shape:
          {"free": {COIN: float}, "freeze": {COIN: float}}
        """
        balances: Dict[str, Dict[str, float]] = {"free": {}, "freeze": {}}

        if self.api_version == "v3":
            data = self._get(
                "/api/v3/account/wallet-balance",
                {"category": self.category},
                signed=True,
            )
            payload = data.get("data", {}) or {}
            wallets = payload.get("currencyWalletList") or payload.get("list") or []
            for w in wallets:
                coin = str(w.get("currency") or w.get("coin") or "").upper()
                if not coin:
                    continue
                free = float(w.get("availableBalance") or 0.0)
                if w.get("frozenBalance") is not None:
                    freeze = float(w.get("frozenBalance") or 0.0)
                elif w.get("freezeBalance") is not None:
                    freeze = float(w.get("freezeBalance") or 0.0)
                elif w.get("locked") is not None:
                    freeze = float(w.get("locked") or 0.0)
                elif w.get("walletBalance") is not None:
                    freeze = max(0.0, float(w.get("walletBalance") or 0.0) - free)
                else:
                    freeze = 0.0
                balances["free"][coin] = free
                balances["freeze"][coin] = freeze
            return balances

        # V2 balances
        try:
            data = self._post("/v2/supplement/user_info.do", {})
            assets = data.get("data", [])
            if isinstance(assets, list):
                for item in assets:
                    coin = item.get("coin", "").upper()
                    if coin:
                        balances["free"][coin] = float(item.get("usableAmt", 0.0))
                        balances["freeze"][coin] = float(item.get("freezeAmt", 0.0))
                return balances
        except Exception as e:
            logger.warning(f"Failed to fetch supplement/user_info.do: {e}")

        data = self._post("/v2/user_info.do", {})
        info = data.get("info", {})
        for k, v in info.get("free", {}).items():
            if k.upper() not in balances["free"]:
                balances["free"][k.upper()] = float(v)
        for k, v in info.get("freeze", {}).items():
            if k.upper() not in balances["freeze"]:
                balances["freeze"][k.upper()] = float(v)
        return balances

    def get_balance(self, asset: str) -> float:
        """Get total balance (free + freeze) for a specific asset."""
        balances = self.get_balances()
        return balances["free"].get(asset.upper(), 0.0) + balances["freeze"].get(asset.upper(), 0.0)

    # ─── Order Management (Private) ───────────────────────────────────────────

    def place_order(
        self,
        symbol: str,
        side: str,
        price: float,
        amount: float,
        order_type: str = "limit",
        custom_id: str = None,
    ) -> dict:
        """
        Place an order on LBank.
        Returns normalized {'order_id', 'side', 'price', 'amount', 'custom_id'}.
        """
        if self.api_version == "v3":
            ot_lower = str(order_type or "limit").strip().lower()
            v3_order_type = "Limit" if ot_lower in ("limit", "maker") else order_type
            time_in_force = "PostOnly" if ot_lower == "maker" else "GTC"
            body: Dict[str, Any] = {
                "category": self.category,
                "symbol": symbol,
                "side": side.upper(),        # BUY / SELL
                "orderType": v3_order_type,  # Limit
                "price": f"{price:.4f}",     # EXBT/USDT price precision = 4 (confirmed by LBank)
                "qty": f"{amount:.2f}",      # quantity precision = 2 (confirmed by LBank)
                "timeInForce": time_in_force,
            }
            if custom_id:
                body["clientOrderId"] = str(custom_id)

            data = self._post("/api/v3/order/create", body)
            order_id = (data.get("data") or {}).get("orderId")
            if not order_id:
                raise LBankAPIError(-1, f"Order placement returned no orderId: {data}")
            logger.info(
                f"✅ Order placed (V3): {side.upper()} {amount:.2f} EXBT "
                f"@ {price:.4f} | ID: {order_id} | custom_id={custom_id}"
            )
            return {
                "order_id": str(order_id),
                "side": side.lower(),
                "price": price,
                "amount": amount,
                "custom_id": custom_id,
            }

        # V2 order placement
        order_type_value = f"{side}_maker" if order_type == "maker" else side
        params: Dict[str, Any] = {
            "symbol": symbol,
            "type": order_type_value,
            "price": f"{price:.8f}",
            "amount": f"{amount:.2f}",
        }
        if custom_id:
            params["custom_id"] = custom_id

        endpoint = (
            "/v2/supplement/create_order.do"
            if custom_id or order_type == "maker"
            else "/v2/create_order.do"
        )
        data = self._post(endpoint, params)
        order_id = data.get("data", {}).get("order_id") or data.get("order_id")
        if not order_id:
            raise LBankAPIError(-1, f"Order placement returned no order_id: {data}")

        logger.info(
            f"✅ Order placed: {side.upper()} {amount:.2f} EXBT "
            f"@ {price:.8f} | ID: {order_id} | custom_id={custom_id}"
        )
        return {
            "order_id": str(order_id),
            "side": side.lower(),
            "price": price,
            "amount": amount,
            "custom_id": custom_id,
        }

    def cancel_order(self, symbol: str, order_id: str) -> bool:
        """Cancel a single order."""
        if self.api_version == "v3":
            try:
                self._post(
                    "/api/v3/order/cancel",
                    {"category": self.category, "symbol": symbol, "orderId": str(order_id)},
                )
                logger.debug(f"Cancelled order (V3): {order_id}")
                return True
            except LBankAPIError as e:
                logger.warning(f"Cancel failed for {order_id}: {e}")
                return False

        try:
            self._post("/v2/cancel_order.do", {"symbol": symbol, "order_id": order_id})
            logger.debug(f"Cancelled order: {order_id}")
            return True
        except LBankAPIError as e:
            logger.warning(f"Cancel failed for {order_id}: {e}")
            return False

    def cancel_all_orders(self, symbol: str) -> int:
        """Cancel all open orders for a symbol. Returns count cancelled."""
        if self.api_version == "v3":
            try:
                data = self._post(
                    "/api/v3/order/cancel-all",
                    {"category": self.category, "symbol": symbol},
                )
                cancelled = len((data.get("data") or {}).get("list", []))
                logger.info(f"Cancelled {cancelled} orders for {symbol} (V3)")
                return cancelled
            except LBankAPIError as e:
                logger.warning(f"cancel_all_orders error: {e}")
                return 0

        orders = self.get_open_orders(symbol)
        cancelled = 0
        for order in orders:
            if self.cancel_order(symbol, order["order_id"]):
                cancelled += 1
            time.sleep(0.1)
        logger.info(f"Cancelled {cancelled} orders for {symbol}")
        return cancelled

    def get_open_orders(self, symbol: str, page: int = 1, page_size: int = 200) -> List[dict]:
        """Get all open/pending orders for a symbol with normalized ownership fields."""
        all_orders: List[dict] = []
        current_page = max(1, int(page))
        page_size = max(1, min(int(page_size), 200))
        max_pages = 100

        if self.api_version == "v3":
            try:
                for _ in range(max_pages):
                    data = self._post(
                        "/api/v3/order/realtime",
                        {
                            "category": self.category,
                            "symbol": symbol,
                            "pageNo": current_page,
                            "pageSize": page_size,
                        },
                    )
                    lst = (data.get("data") or {}).get("list", [])
                    if not isinstance(lst, list):
                        break
                    for o in lst:
                        if not isinstance(o, dict):
                            continue
                        oid = str(o.get("orderId") or o.get("order_id") or "")
                        side_lower = str(o.get("side") or "").lower()
                        cid = (
                            o.get("clientOrderId")
                            or o.get("custom_id")
                            or o.get("customer_id")
                        )
                        all_orders.append({
                            "order_id": oid,
                            "custom_id": cid,
                            "type": side_lower,
                            "side": side_lower,
                            "price": o.get("price"),
                            "amount": o.get("qty"),
                            "deal_amount": o.get("cumExecQty", 0),
                            "status": o.get("orderStatus"),
                        })
                    if len(lst) < page_size:
                        break
                    current_page += 1
            except LBankAPIError as e:
                logger.warning(f"get_open_orders error (V3): {e}")
                raise

            unique_orders: List[dict] = []
            seen_ids = set()
            for order in all_orders:
                oid = order.get("order_id", "")
                if oid and oid in seen_ids:
                    continue
                if oid:
                    seen_ids.add(oid)
                unique_orders.append(order)
            return unique_orders

        # V2 open orders
        try:
            for _ in range(max_pages):
                data = self._post(
                    "/v2/orders_info_no_deal.do",
                    {
                        "symbol": symbol,
                        "current_page": str(current_page),
                        "page_length": str(page_size),
                    },
                )
                payload = data.get("data", {})
                orders = payload.get("orders")
                if orders is None:
                    orders = payload.get("order_list", [])
                if not isinstance(orders, list):
                    logger.warning(
                        f"Unexpected open-order response schema on page "
                        f"{current_page}: {type(orders).__name__}"
                    )
                    break

                logger.info(f"Open orders page {current_page}: {len(orders)} orders")
                for order in orders:
                    if isinstance(order, dict):
                        cid = order.get("custom_id") or order.get("customer_id")
                        order["custom_id"] = cid
                all_orders.extend(orders)
                if len(orders) < page_size:
                    break
                current_page += 1
            else:
                logger.warning(
                    f"Open-order pagination reached safety limit "
                    f"({max_pages} pages) for {symbol}"
                )

            unique_orders = []
            seen_ids = set()
            for order in all_orders:
                oid = str(order.get("order_id", "") or "")
                if oid and oid in seen_ids:
                    continue
                if oid:
                    seen_ids.add(oid)
                unique_orders.append(order)
            logger.info(f"Total open orders for {symbol}: {len(unique_orders)} unique orders")
            return unique_orders
        except LBankAPIError as e:
            logger.warning(f"get_open_orders error: {e}")
            raise

    def get_order_status(self, symbol: str, order_id: str) -> dict:
        """Get status/detail of a specific order."""
        if self.api_version == "v3":
            data = self._post(
                "/api/v3/order/user/his/detail",
                {"category": self.category, "symbol": symbol, "orderId": str(order_id)},
            )
            return data.get("data", {})

        data = self._post(
            "/v2/orders_info.do",
            {"symbol": symbol, "order_id": order_id},
        )
        return data.get("data", {}).get("order_list", [{}])[0]

    # ─── Utility ──────────────────────────────────────────────────────────────

    def ping(self) -> bool:
        """Test API connectivity."""
        try:
            if self.api_version == "v3":
                data = self._post("/api/v3/market/time", {}, signed=True)
                logger.info(
                    f"LBank V3 API connected. Server time: {(data.get('data') or {}).get('serverTime')}"
                )
                return True
            data = self._get("/v2/timestamp.do")
            logger.info(f"LBank API connected. Server time: {data.get('data')}")
            return True
        except Exception as e:
            logger.error(f"LBank ping failed ({self.api_version.upper()}): {e}")
            return False
