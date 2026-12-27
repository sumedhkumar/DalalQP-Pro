"""Angel One SmartAPI: session, instrument master, market quotes, shortlist candles and tick stream.

Everything network-facing is injectable so it can be tested against mocked responses.
Historical candles are requested only for the shortlist and open positions, one at a time.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import ssl
import threading
import time
from pathlib import Path

from ..clock import BAR, IST, OPEN_MIN, from_ts, minute_of_day, now_ist, session_open_ts
from ..settings import CACHE_DIR
from .base import INDEX, BarStore, Quote, Series

log = logging.getLogger("dalal.angel")
# verified reachable on 2026-12-26 (GET; the server answers HEAD with 404)
MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
NIFTY_TOKEN = "99926000"
NSE_CM, MODE_QUOTE = 1, 2


class AngelError(RuntimeError):
    pass


def quiet_sdk_logging() -> None:
    """The SDK logs request headers and login bodies on errors. Those contain secrets, so silence it."""
    try:
        import logzero

        logzero.logger.disabled = True
    except ImportError:
        pass
    for name in ("SmartApi", "SmartApi.smartConnect", "smartConnect", "websocket"):
        logging.getLogger(name).disabled = True


class RateLimiter:
    def __init__(self, interval: float, sleep=time.sleep, clock=time.monotonic):
        self.interval, self.sleep, self.clock = interval, sleep, clock
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self.clock()
            if now < self._next:
                self.sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


class AngelSession:
    """Log in with key, client code, PIN and a generated TOTP. Refreshed daily."""

    def __init__(self, env, client_factory=None):
        self.env = env  # callable returning the .env values
        self.client_factory = client_factory
        self.api = None
        self.auth_token = self.feed_token = self.client_code = ""
        self.day = None
        self._lock = threading.Lock()

    def configured(self) -> bool:
        e = self.env()
        return all(e.get(k) for k in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"))

    def login(self, force: bool = False):
        with self._lock:
            if self.api is not None and self.day == now_ist().date() and not force:
                return self.api
            if not self.configured():
                raise AngelError("Add your API key, client code, PIN and TOTP secret first")
            e = self.env()
            try:
                import pyotp

                totp = pyotp.TOTP(e["ANGEL_TOTP_SECRET"].replace(" ", "")).now()
            except Exception:
                raise AngelError("The TOTP secret is not valid base32") from None
            try:
                if self.client_factory:
                    api = self.client_factory(e["ANGEL_API_KEY"])
                else:
                    from SmartApi import SmartConnect

                    api = SmartConnect(api_key=e["ANGEL_API_KEY"], timeout=12)
                quiet_sdk_logging()
                res = api.generateSession(e["ANGEL_CLIENT_CODE"], e["ANGEL_PIN"], totp)
            except AngelError:
                raise
            except Exception as exc:
                raise AngelError(f"Login failed ({type(exc).__name__}). Check the keys and your connection") from None
            if not res or not res.get("status"):
                reason = str((res or {}).get("message") or "rejected")[:120]
                code = str((res or {}).get("errorcode") or "")[:12]
                raise AngelError(f"Angel One refused the login: {reason} {code}".strip())
            data = res.get("data") or {}
            self.api = api
            self.auth_token = data.get("jwtToken", "")
            self.feed_token = data.get("feedToken", "") or api.getfeedToken()
            self.client_code = e["ANGEL_CLIENT_CODE"]
            self.day = now_ist().date()
            return api

    def reset(self) -> None:
        self.api, self.day = None, None


class Instruments:
    """NSE -EQ symbols mapped to tokens and tick sizes, cached once a day."""

    def __init__(self, cache_dir: Path | None = None, fetch=None):
        self.path = (cache_dir or CACHE_DIR) / "instruments.json"
        self.fetch = fetch
        self.map: dict[str, dict] = {}

    def load(self) -> None:
        if self.map and self.path.exists() and dt.date.fromtimestamp(self.path.stat().st_mtime) == dt.date.today():
            return
        fresh = self.path.exists() and dt.date.fromtimestamp(self.path.stat().st_mtime) == dt.date.today()
        if fresh:
            self.map = json.loads(self.path.read_text(encoding="utf-8"))
            return
        try:
            if self.fetch:
                rows = self.fetch()
            else:
                import httpx

                rows = httpx.get(MASTER_URL, timeout=90).raise_for_status().json()
        except Exception as exc:
            if self.path.exists():
                self.map = json.loads(self.path.read_text(encoding="utf-8"))
                return
            raise AngelError(f"Could not download the instrument list ({type(exc).__name__})") from None
        self.map = self.parse(rows)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.map), encoding="utf-8")

    @staticmethod
    def parse(rows: list[dict]) -> dict[str, dict]:
        out = {}
        for r in rows:
            symbol = r.get("symbol", "")
            if r.get("exch_seg") == "NSE" and symbol.endswith("-EQ"):
                out[symbol[:-3]] = {"token": str(r["token"]), "trading": symbol,
                                    "tick": float(r.get("tick_size") or 0) / 100 or None}  # given in paise
        return out

    def get(self, symbol: str) -> dict:
        if symbol not in self.map:
            self.load()
        if symbol not in self.map:
            raise AngelError(f"{symbol} is not in the NSE instrument list")
        return self.map[symbol]


def feed_time(rows: list[dict]) -> float | None:
    """Newest exchange time in a batch of quotes ("26-Nov-2026 10:46:10", IST), or None if there is none."""
    best = None
    for row in rows:
        try:
            ts = dt.datetime.strptime(str(row.get("exchFeedTime")), "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).timestamp()
        except ValueError:
            continue
        best = ts if best is None else max(best, ts)
    return best


class AngelProvider(BarStore):
    badge = "LIVE"
    name = "Angel One SmartAPI"

    def __init__(self, session: AngelSession, instruments: Instruments, history: BarStore | None = None,
                 sleep=time.sleep, clock=time.time):
        super().__init__()
        self.session, self.instruments = session, instruments
        self.history = history  # cached candles, used for relative volume and index history
        self.clock = clock
        self.sleep = sleep
        self.quote_limit = RateLimiter(1.05, sleep)
        self.candle_limit = RateLimiter(0.6, sleep)
        self.quotes: dict[str, dict] = {}
        self.last_data = 0.0
        self.forming: dict[str, list] = {}  # symbol -> [bar_start, o, h, l, c, volume at start, volume]
        self.backfilled: dict[str, int] = {}
        self.ws = None
        self.ws_thread: threading.Thread | None = None
        self.ws_tokens: dict[str, str] = {}
        self.errors = 0
        self._lock = threading.RLock()
        self._stop = threading.Event()

    def sessions(self) -> list[str]:
        return [now_ist().date().isoformat()]

    def tick_size(self, symbol: str) -> float | None:
        return (self.instruments.map.get(symbol) or {}).get("tick")

    def data_age(self, t: int) -> float:
        return max(0.0, self.clock() - self.last_data) if self.last_data else float("inf")

    def _saw(self, exchange_ts: float | None) -> None:
        now = self.clock()
        self.last_data = max(self.last_data, min(now, exchange_ts) if exchange_ts else now)

    # ------------------------------------------------------------------ quotes
    def _call(self, fn, limiter: RateLimiter, tries: int = 4):
        delay = 1.0
        for attempt in range(tries):
            limiter.wait()
            try:
                res = fn(self.session.login())
                if res and res.get("status"):
                    self.errors = 0
                    return res.get("data")
                code = str((res or {}).get("errorcode") or "")
                if code in ("AG8001", "AB1010"):  # expired session
                    self.session.reset()
                raise AngelError(f"{(res or {}).get('message') or 'request failed'} {code}".strip())
            except Exception as exc:
                self.errors += 1
                if attempt == tries - 1:
                    raise AngelError(str(exc)[:160]) from None
                self.sleep(delay)
                delay *= 2

    def refresh_quotes(self, symbols: list[str]) -> None:
        """FULL-mode market quotes in batches of 50 tokens."""
        self.instruments.load()
        tokens = {}
        for s in symbols:
            info = self.instruments.map.get(s)
            if info:
                tokens[info["token"]] = s
        tokens[NIFTY_TOKEN] = INDEX
        ids = list(tokens)
        for i in range(0, len(ids), 50):
            batch = ids[i:i + 50]
            data = self._call(lambda api: api.getMarketData("FULL", {"NSE": batch}), self.quote_limit)
            rows = (data or {}).get("fetched", [])
            for row in rows:
                symbol = tokens.get(str(row.get("symbolToken")))
                if symbol:
                    self.quotes[symbol] = row
            if rows:  # age is measured from the exchange's time, so a frozen feed counts as stale
                self._saw(feed_time(rows))

    def snapshot(self, symbols: list[str], day: str, t: int) -> list[Quote]:
        out = []
        start = session_open_ts(dt.date.fromisoformat(day))
        slot = max(0, min(74, (t - start) // BAR - 1))
        for symbol in symbols:
            row = self.quotes.get(symbol)
            if not row:
                continue
            price, prev = float(row.get("ltp") or 0), float(row.get("close") or 0)
            if price <= 0 or prev <= 0:
                continue
            volume = float(row.get("tradeVolume") or 0)
            vwap = float(row.get("avgPrice") or 0) or price
            base, count = 0.0, 0
            if self.history is not None:
                p = self.history._panel(symbol, day) or self._baseline(symbol)
                if p is not None:
                    base, count = float(p["base"][slot]), p["history"]
            opened = float(row.get("open") or price)
            upper, lower = float(row.get("upperCircuit") or 0), float(row.get("lowerCircuit") or 0)
            out.append(Quote(
                symbol=symbol, price=price, prev_close=prev, change=(price / prev - 1) * 100, open=opened,
                high=float(row.get("high") or price), low=float(row.get("low") or price),
                gap=(opened / prev - 1) * 100, vwap=vwap, volume=volume, turnover=volume * vwap,
                relvol=volume / base if base else 0.0, relvol_sessions=count,
                locked=bool((upper and price >= upper) or (lower and price <= lower)),
                spark=[round(float(x), 2) for x in self.candles(symbol, t, 24).c] or [price]))
        return out

    def _baseline(self, symbol: str) -> dict | None:
        """Relative-volume baseline from the newest cached session."""
        s = self.history.series.get(symbol) if self.history else None
        if s is None or not len(s):
            return None
        return self.history._panel(symbol, from_ts(int(s.ts[-1])).date().isoformat())

    def prev_day(self, symbol: str, day: str):
        row = self.quotes.get(symbol)
        s = self.series.get(symbol)
        if s is not None and len(s):
            start = session_open_ts(dt.date.fromisoformat(day))
            before = s.ts < start
            if before.any():
                last = from_ts(int(s.ts[before][-1])).date()
                mask = before & (s.ts >= session_open_ts(last))
                close = float(row["close"]) if row and row.get("close") else float(s.c[before][-1])
                return float(s.h[mask].max()), float(s.l[mask].min()), close
        return None

    # ------------------------------------------------------------------ candles
    def backfill(self, symbol: str, t: int | None = None) -> None:
        """Queue one getCandleData call for a shortlisted symbol; cached until the next candle closes."""
        t = t or int(self.clock())
        closed = t - (t % BAR)
        if self.backfilled.get(symbol, 0) >= closed:
            return
        token = NIFTY_TOKEN if symbol == INDEX else self.instruments.get(symbol)["token"]
        have = self.series.get(symbol)
        first = from_ts(t) - dt.timedelta(days=8 if have is None else 2)
        params = {"exchange": "NSE", "symboltoken": token, "interval": "FIVE_MINUTE",
                  "fromdate": first.strftime("%Y-%m-%d 09:15"), "todate": from_ts(t).strftime("%Y-%m-%d %H:%M")}
        data = self._call(lambda api: api.getCandleData(params), self.candle_limit)
        rows = []
        for r in data or []:
            start = int(dt.datetime.fromisoformat(r[0]).astimezone(IST).timestamp())
            if start + BAR <= t:
                rows.append((start, r[1], r[2], r[3], r[4], r[5]))
        with self._lock:
            self.put(symbol, (have or Series.empty()).merge(Series.from_rows(rows)))
        self.backfilled[symbol] = closed

    # ------------------------------------------------------------------ ticks
    def on_tick(self, symbol: str, price: float, day_volume: float, ts: float) -> None:
        """Build 5-minute candles from ticks."""
        self._saw(ts)
        row = self.quotes.get(symbol)
        if row is not None:
            row["ltp"] = price
            row["tradeVolume"] = day_volume or row.get("tradeVolume")
        m = minute_of_day(ts)
        if not OPEN_MIN <= m < 15 * 60 + 30:
            return
        start = int(ts - ts % BAR)
        with self._lock:
            f = self.forming.get(symbol)
            if f and f[0] != start:
                self._commit(symbol, f)
                f = None
            if not f:
                self.forming[symbol] = [start, price, price, price, price, day_volume, day_volume]
            else:
                f[2], f[3], f[4], f[6] = max(f[2], price), min(f[3], price), price, day_volume

    def _commit(self, symbol: str, f: list) -> None:
        start, o, h, l, c, v0, v1 = f
        bar = Series.from_rows([(start, o, h, l, c, max(0.0, v1 - v0))])
        self.put(symbol, self.series.get(symbol, Series.empty()).merge(bar))

    def close_bars(self, t: int) -> None:
        with self._lock:
            for symbol, f in list(self.forming.items()):
                if f[0] + BAR <= t:
                    self._commit(symbol, f)
                    del self.forming[symbol]

    def candle_at(self, symbol: str, t: int):
        self.close_bars(t)
        return super().candle_at(symbol, t)

    def last_price(self, symbol: str, t: int) -> float | None:
        row = self.quotes.get(symbol)
        return float(row["ltp"]) if row and row.get("ltp") else super().last_price(symbol, t)

    def subscribe(self, symbols: list[str]) -> None:
        """Stream the shortlist and open positions; reconnects automatically."""
        wanted = {self.instruments.get(s)["token"]: s for s in symbols if s != INDEX}
        if wanted.keys() == self.ws_tokens.keys() and self.ws_thread and self.ws_thread.is_alive():
            return
        self.ws_tokens = wanted
        if self.ws is not None:
            try:
                self.ws.close_connection()  # the loop reconnects with the new list
            except Exception:
                pass
        if not (self.ws_thread and self.ws_thread.is_alive()):
            self.ws_thread = threading.Thread(target=self._stream, daemon=True, name="angel-ws")
            self.ws_thread.start()

    def _make_socket(self):
        import websocket
        from SmartApi.smartWebSocketV2 import SmartWebSocketV2

        class VerifiedSocket(SmartWebSocketV2):
            def connect(inner):  # the SDK disables certificate checks; keep them on
                headers = {"Authorization": inner.auth_token, "x-api-key": inner.api_key,
                           "x-client-code": inner.client_code, "x-feed-token": inner.feed_token}
                inner.wsapp = websocket.WebSocketApp(
                    inner.ROOT_URI, header=headers, on_open=inner._on_open, on_error=inner._on_error,
                    on_close=inner._on_close, on_data=inner._on_data, on_ping=inner._on_ping, on_pong=inner._on_pong)
                inner.wsapp.run_forever(sslopt={"cert_reqs": ssl.CERT_REQUIRED}, ping_interval=inner.HEART_BEAT_INTERVAL)

        s = self.session
        ws = VerifiedSocket(s.auth_token, s.env()["ANGEL_API_KEY"], s.client_code, s.feed_token, max_retry_attempt=0)
        quiet_sdk_logging()
        return ws

    def handle_message(self, msg: dict) -> None:
        symbol = self.ws_tokens.get(str(msg.get("token")))
        if symbol and msg.get("last_traded_price"):
            self.on_tick(symbol, msg["last_traded_price"] / 100, float(msg.get("volume_trade_for_the_day") or 0),
                         (msg.get("exchange_timestamp") or self.clock() * 1000) / 1000)

    def _stream(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            try:
                self.session.login()
                ws = self.ws = self._make_socket()
                tokens = list(self.ws_tokens)
                ws.on_open = lambda wsapp: ws.subscribe("dalalpilot", MODE_QUOTE, [{"exchangeType": NSE_CM, "tokens": tokens}])
                ws.on_data = lambda wsapp, msg: self.handle_message(msg)
                started = time.monotonic()
                ws.connect()
                delay = 1.0 if time.monotonic() - started > 30 else min(30.0, delay * 2)
            except Exception as exc:
                log.warning("stream error: %s", type(exc).__name__)
                delay = min(30.0, delay * 2)
            self.backfilled.clear()  # fill any gap on the next request
            self._stop.wait(delay)

    def close(self) -> None:
        self._stop.set()
        if self.ws is not None:
            try:
                self.ws.close_connection()
            except Exception:
                pass
