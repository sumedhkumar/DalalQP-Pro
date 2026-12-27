"""The News Reader: recent headlines per stock, scored by a word list, never newer than the clock on screen.

Headlines come from Yahoo Finance. It only serves recent ones, so replays of older sessions usually have
none, and then news has no effect. The demo strategy may show made-up headlines, always labelled DEMO.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
import time
import zlib

log = logging.getLogger("dalal.news")
WINDOW = 72 * 3600
REFRESH = 600  # seconds between downloads for one stock

GOOD = set("beat beats surge surges jump jumps rally rallies gain gains profit growth record upgrade upgrades buy "
           "outperform wins win order orders approval dividend buyback expansion strong rises rise soars high".split())
BAD = set("miss misses fall falls drop drops slump plunge loss losses downgrade downgrades sell underperform probe "
          "fraud penalty fine raid resign resigns cut cuts weak decline declines default lawsuit ban crash low".split())

DEMO_HEADLINES = [
    ("{s} wins a large new order (demo)", 1), ("Brokerage upgrades {s} on strong outlook (demo)", 1),
    ("{s} quarterly profit growth beats estimates (demo)", 1), ("{s} faces regulatory probe (demo)", -1),
    ("Brokerage downgrades {s}, sees weak demand (demo)", -1), ("{s} shares in focus ahead of board meeting (demo)", 0),
]


def sentiment(title: str) -> float:
    words = re.findall(r"[a-z]+", title.lower())
    good, bad = sum(w in GOOD for w in words), sum(w in BAD for w in words)
    return 0.0 if good == bad else (good - bad) / (good + bad)


def adjustment(score: float, side: str, weight: int) -> int:
    """Points added to a setup score: news that agrees with the trade helps, news against it hurts."""
    return round(score * weight) * (1 if side == "LONG" else -1)


def yahoo_headlines(symbol: str) -> list[tuple[int, str, str]]:
    import yfinance as yf

    from ..data.yahoo import http_session

    out = []
    for item in yf.Ticker(f"{symbol}.NS", session=http_session()).news or []:
        body = item.get("content") or item
        title = body.get("title")
        when = body.get("pubDate") or body.get("providerPublishTime")
        if not title or not when:
            continue
        ts = int(when) if isinstance(when, (int, float)) else int(dt.datetime.fromisoformat(str(when).replace("Z", "+00:00")).timestamp())
        publisher = (body.get("provider") or {}).get("displayName") or body.get("publisher") or "Yahoo Finance"
        out.append((ts, str(title)[:160], str(publisher)[:40]))
    return out


class NewsReader:
    def __init__(self, fetch=None):
        self.fetch = fetch
        self.cache: dict[str, tuple[float, list]] = {}
        self.pending: set[str] = set()
        self.lock = threading.Lock()

    def _download(self, symbol: str) -> None:
        try:
            rows = self.fetch(symbol)
        except Exception as exc:
            log.warning("no news for %s: %s", symbol, type(exc).__name__)
            rows = []
        with self.lock:
            self.cache[symbol] = (time.time(), rows)
            self.pending.discard(symbol)

    def _rows(self, symbol: str) -> list:
        """Cached headlines; a download runs in the background so trading never waits for it."""
        if self.fetch is None:
            return []
        with self.lock:
            at, rows = self.cache.get(symbol, (0.0, []))
            if time.time() - at > REFRESH and symbol not in self.pending:
                self.pending.add(symbol)
                threading.Thread(target=self._download, args=(symbol,), daemon=True, name="news").start()
        return rows

    def read(self, symbol: str, t: int, demo: bool = False) -> dict:
        seen = sorted((r for r in self._rows(symbol) if t - WINDOW <= r[0] <= t), reverse=True)[:3]
        heads = [{"title": title, "publisher": publisher, "ts": ts, "score": round(sentiment(title), 2)}
                 for ts, title, publisher in seen]
        label = "YAHOO" if heads else "NONE"
        if not heads and demo:
            text, score = DEMO_HEADLINES[zlib.crc32(f"{symbol}|{t // 86400}".encode()) % len(DEMO_HEADLINES)]
            heads = [{"title": text.format(s=symbol), "publisher": "Demo", "ts": t, "score": float(score)}]
            label = "DEMO"
        total = sum(h["score"] for h in heads) / len(heads) if heads else 0.0
        return {"symbol": symbol, "sentiment": round(total, 2), "headlines": heads, "source": label}
