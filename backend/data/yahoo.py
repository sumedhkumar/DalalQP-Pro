"""Yahoo Finance candles (via yfinance) with batching, retry/backoff and a disk cache.

Replay offers only complete NSE sessions that are more than 30 days old (SEBI's education rule on
price data) and still inside Yahoo's 60-day window of 5-minute candles.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import shutil
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from ..clock import now_ist
from ..settings import CACHE_DIR
from .base import INDEX, BarStore, Series

log = logging.getLogger("dalal.yahoo")
BATCH = 50
LAG_DAYS = 30
WINDOW_DAYS = 59


def ascii_ca_bundle() -> str:
    """certifi's certificates at a path libcurl can open: on Windows it cannot read non-English folder names."""
    import certifi

    path = certifi.where()
    if path.isascii():
        return path
    for base in (tempfile.gettempdir(), os.environ.get("LOCALAPPDATA", ""), os.environ.get("PROGRAMDATA", "")):
        if base and base.isascii() and os.path.isdir(base):
            folder = os.path.join(base, "dalal-pilot-92")
            os.makedirs(folder, exist_ok=True)
            return shutil.copyfile(path, os.path.join(folder, "cacert.pem"))
    return path


@lru_cache(maxsize=1)
def http_session():
    """One browser-like session for every Yahoo request, with certificate checks on."""
    from curl_cffi import requests

    return requests.Session(impersonate="chrome", verify=ascii_ca_bundle())


def ticker(symbol: str) -> str:
    return symbol if symbol.startswith("^") else f"{symbol}.NS"


def frame_to_series(df: pd.DataFrame) -> Series:
    """Clean a yfinance frame: drop NaN and impossible rows, convert to IST epoch seconds."""
    if df is None or df.empty:
        return Series.empty()
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    df = df[(df["Low"] > 0) & (df["High"] >= df["Low"])]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        return Series.empty()
    idx = df.index
    idx = idx.tz_localize("Asia/Kolkata") if idx.tz is None else idx.tz_convert("Asia/Kolkata")
    ts = (idx.tz_convert("UTC").tz_localize(None).to_numpy().astype("datetime64[s]")).astype(np.int64)
    mins = idx.hour * 60 + idx.minute
    keep = np.asarray((mins >= 555) & (mins < 930) & ((mins - 555) % 5 == 0))
    col = lambda n: df[n].to_numpy(dtype=float)[keep]
    return Series(ts[keep], col("Open"), col("High"), col("Low"), col("Close"), np.nan_to_num(col("Volume")))


def frame_to_daily(df: pd.DataFrame) -> dict[str, tuple[float, float, float]]:
    if df is None or df.empty:
        return {}
    df = df.dropna(subset=["High", "Low", "Close"])
    return {i.date().isoformat(): (float(h), float(l), float(c))
            for i, h, l, c in zip(df.index, df["High"], df["Low"], df["Close"])}


def download(symbols: list[str], period: str, interval: str, retries: int = 3) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    delay = 2.0
    for attempt in range(retries):
        try:
            data = yf.download([ticker(s) for s in symbols], period=period, interval=interval,
                               group_by="ticker", auto_adjust=False, progress=False, threads=True, timeout=20,
                               session=http_session())
            out = {}
            for s in symbols:
                t = ticker(s)
                if isinstance(data.columns, pd.MultiIndex) and t in data.columns.get_level_values(0):
                    frame = data[t].dropna(how="all")
                    if not frame.empty:
                        out[s] = frame
            if out:
                return out
            raise RuntimeError("empty response")
        except Exception as exc:
            log.warning("yahoo download attempt %d failed: %s", attempt + 1, exc)
            if attempt < retries - 1:
                time.sleep(delay)
                delay *= 2
    return {}


class YahooStore(BarStore):
    """Disk-cached Yahoo history. badge REPLAY restricts sessions to the lagged window."""

    badge = "REPLAY"
    name = "Yahoo Finance replay"

    def __init__(self, cache_dir: Path | None = None, offline: bool = False):
        super().__init__()
        self.dir = (cache_dir or CACHE_DIR) / "bars"
        self.offline = offline
        self.failed: set[str] = set()
        self._lock = threading.Lock()

    def _path(self, symbol: str) -> Path:
        return self.dir / (symbol.replace("^", "_").replace("&", "_and_") + ".npz")

    def load_cached(self, symbol: str) -> bool:
        path = self._path(symbol)
        if not path.exists():
            return False
        try:
            z = np.load(path, allow_pickle=False)
            series = Series(z["ts"], z["o"], z["h"], z["l"], z["c"], z["v"])
            daily = {str(d): (float(a), float(b), float(c)) for d, (a, b, c) in zip(z["dd"], z["dv"])}
            self.put(symbol, series, daily)
            return True
        except Exception as exc:
            log.warning("bad cache file %s: %s", path.name, exc)
            return False

    def save(self, symbol: str) -> None:
        s = self.series[symbol]
        d = self.daily.get(symbol, {})
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(symbol).with_suffix(".tmp.npz")
        np.savez_compressed(tmp, ts=s.ts, o=s.o, h=s.h, l=s.l, c=s.c, v=s.v,
                            dd=np.array(sorted(d), dtype="U10"),
                            dv=np.array([d[k] for k in sorted(d)], dtype=float).reshape(-1, 3))
        tmp.replace(self._path(symbol))

    def fresh(self, symbol: str) -> bool:
        path = self._path(symbol)
        return path.exists() and time.time() - path.stat().st_mtime < 20 * 3600

    def fetch(self, symbols: list[str], progress=None) -> None:
        """Make sure candles exist for these symbols, downloading what is missing or stale."""
        with self._lock:
            need = []
            for s in symbols:
                if s not in self.series:
                    self.load_cached(s)
                if not self.offline and not self.fresh(s):
                    need.append(s)
            done = len(symbols) - len(need)
            if progress:
                progress(done, len(symbols))
            for i in range(0, len(need), BATCH):
                batch = need[i:i + BATCH]
                intraday = download(batch, "60d", "5m")
                daily = download(batch, "6mo", "1d") if intraday else {}
                for s in batch:
                    series = frame_to_series(intraday.get(s))
                    if len(series):
                        # keep older cached candles that have slid out of Yahoo's window
                        merged = self.series.get(s, Series.empty()).merge(series)
                        self.put(s, merged, frame_to_daily(daily.get(s)))
                        self.save(s)
                        self.failed.discard(s)
                    elif s not in self.series:
                        self.failed.add(s)  # delisted or unavailable
                done += len(batch)
                if progress:
                    progress(done, len(symbols))
                if not intraday:
                    break  # offline: do not keep hammering

    def sessions(self) -> list[str]:
        today = now_ist().date()
        lo = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
        hi = (today - dt.timedelta(days=LAG_DAYS + 1)).isoformat()
        complete = [d for d in super().sessions() if d <= hi]
        inside = [d for d in complete if d >= lo]
        # offline with an ageing cache: keep the lagged sessions that are cached
        return inside or (complete if self.offline or not inside else [])


class DelayedStore(YahooStore):
    """Today's candles from Yahoo, polled gently. Labelled DELAYED; never sends real orders."""

    badge = "DELAYED"
    name = "Yahoo Finance (delayed)"
    POLL = 60

    def __init__(self, cache_dir: Path | None = None, offline: bool = False):
        super().__init__(cache_dir, offline)
        self.polled_at = 0.0

    def poll(self, symbols: list[str]) -> bool:
        if self.offline or time.time() - self.polled_at < self.POLL:
            return False
        self.polled_at = time.time()
        got = False
        for i in range(0, len(symbols), BATCH):
            batch = symbols[i:i + BATCH]
            for s, df in download(batch, "1d", "5m", retries=2).items():
                new = frame_to_series(df)
                if len(new):
                    self.put(s, self.series.get(s, Series.empty()).merge(new))
                    got = True
        return got

    def sessions(self) -> list[str]:
        s = self.series.get(INDEX)
        if s is None or not len(s):
            return []
        return [dt.datetime.fromtimestamp(int(s.ts[-1]), now_ist().tzinfo).date().isoformat()]
