"""Market-data layer (Yahoo Finance via yfinance; AMFI mutual fund NAVs via mftool).

UI-agnostic, in-memory cached. External market data is indicative.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import yfinance as yf
from casparser_isin import MFISINDb

INDICES = [
    ("^NSEI", "Nifty 50"),
    ("^BSESN", "Sensex"),
    ("^NSEBANK", "Bank Nifty"),
    ("^INDIAVIX", "India VIX"),
    ("USDINR=X", "USD / INR"),
    ("GC=F", "Gold (USD)"),
    ("BZ=F", "Brent crude"),
]

_lock = threading.Lock()
_cache: dict[str, tuple[float, object]] = {}
_symbol_cache: dict[str, str | None] = {}


def _cached(key: str, ttl: float, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (now, val)
    return val


def _f(v):
    try:
        v = float(v)
        return v if v == v else None  # drop NaN
    except (TypeError, ValueError):
        return None


def resolve_symbol(isin: str, advisory_ticker: str = "") -> str | None:
    """Map a holding to a Yahoo symbol: advisory ticker first, then ISIN search (NSE preferred)."""
    key = f"{isin}|{advisory_ticker}"
    if key in _symbol_cache:
        return _symbol_cache[key]
    sym = None
    t = (advisory_ticker or "").strip()
    if ":" in t:
        ex, code = t.split(":", 1)
        sym = f"{code.strip()}{'.BO' if ex.strip().upper() == 'BSE' else '.NS'}"
    if sym is None and isin:
        try:
            quotes = yf.Search(isin, max_results=6).quotes
            syms = [q.get("symbol", "") for q in quotes]
            sym = next((s for s in syms if s.endswith(".NS")), None) or next(
                (s for s in syms if s.endswith(".BO")), None
            )
        except Exception:
            sym = None
    _symbol_cache[key] = sym
    return sym


def _quote(sym: str) -> dict:
    def load():
        try:
            fi = yf.Ticker(sym).fast_info
            price, prev = _f(fi.last_price), _f(fi.previous_close)
            return {
                "symbol": sym,
                "price": price,
                "prev_close": prev,
                "change": (price - prev) if price is not None and prev else None,
                "change_pct": ((price / prev - 1) * 100) if price is not None and prev else None,
                "year_high": _f(fi.year_high),
                "year_low": _f(fi.year_low),
                "market_cap": _f(fi.market_cap),
                "currency": fi.currency,
            }
        except Exception:
            return {"symbol": sym, "price": None}

    return _cached(f"q:{sym}", 60, load)


def holdings_quotes(holdings: list[dict]) -> list[dict]:
    """holdings: [{isin, name, units, ticker}] -> same order with live data merged in."""

    def one(h):
        sym = resolve_symbol(h.get("isin", ""), h.get("ticker", ""))
        q = _quote(sym) if sym else {"symbol": None, "price": None}
        units = _f(h.get("units")) or 0
        price, prev = q.get("price"), q.get("prev_close")
        return {
            "isin": h.get("isin"),
            **q,
            "live_value": units * price if price is not None else None,
            "day_pnl": units * (price - prev) if price is not None and prev else None,
        }

    with ThreadPoolExecutor(max_workers=10) as ex:
        return list(ex.map(one, holdings))


_mf_symbol_cache: dict[str, str | None] = {}
_amfi_code_cache: dict[str, str | None] = {}
_mf_tool_lock = threading.Lock()
_mf_tool = None


def _get_mftool():
    """Lazily instantiate a shared Mftool client (downloads scheme codes once)."""
    global _mf_tool
    if _mf_tool is not None:
        return _mf_tool
    with _mf_tool_lock:
        if _mf_tool is None:
            from mftool import Mftool

            _mf_tool = Mftool()
    return _mf_tool


def _resolve_amfi_code(isin: str) -> str | None:
    """Map a mutual fund ISIN to its AMFI scheme code via casparser-isin."""
    if isin in _amfi_code_cache:
        return _amfi_code_cache[isin]
    code = None
    try:
        with MFISINDb() as db:
            rows = db.direct_isin_lookup(isin)
            if rows:
                raw = rows[0].get("amfi_code")
                code = str(raw).strip() if raw else None
    except Exception:
        code = None
    _amfi_code_cache[isin] = code
    return code


def _iso_amfi_date(date_str: str | None) -> str | None:
    """Convert AMFI DD-MM-YYYY date strings to ISO YYYY-MM-DD."""
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str.strip(), "%d-%m-%Y").date().isoformat()
    except ValueError:
        return date_str


def _build_mf_payload(
    isin: str,
    symbol: str | None,
    nav: float | None,
    prev: float | None,
    nav_date: str | None,
) -> dict:
    return {
        "isin": isin,
        "symbol": symbol,
        "nav": nav,
        "prev_nav": prev,
        "nav_date": nav_date,
        "change": (nav - prev) if nav is not None and prev else None,
        "change_pct": ((nav / prev - 1) * 100) if nav is not None and prev else None,
    }


def _mf_nav_amfi(isin: str) -> dict | None:
    """Fetch latest and previous end-of-day NAV from AMFI via mftool."""
    code = _resolve_amfi_code(isin)
    if not code:
        return None
    try:
        hist = _get_mftool().get_scheme_historical_nav(code, as_Dataframe=False)
    except Exception:
        return None
    if not isinstance(hist, dict):
        return None
    data = hist.get("data")
    if not isinstance(data, list) or not data:
        return None
    valid = [(row, _f(row.get("nav"))) for row in data if isinstance(row, dict)]
    valid = [(row, val) for row, val in valid if val is not None]
    if not valid:
        return None
    latest_row, nav = valid[0]
    prev = valid[1][1] if len(valid) > 1 else None
    return _build_mf_payload(
        isin,
        f"AMFI:{code}",
        nav,
        prev,
        _iso_amfi_date(latest_row.get("date")),
    )


def resolve_mf_symbol(isin: str) -> str | None:
    """Map a mutual fund ISIN to its Yahoo symbol (Morningstar-style, e.g. 0P0000XVTL.BO)."""
    if isin in _mf_symbol_cache:
        return _mf_symbol_cache[isin]
    sym = None
    try:
        quotes = yf.Search(isin, max_results=6).quotes
        sym = next((q.get("symbol") for q in quotes if q.get("quoteType") == "MUTUALFUND"), None)
    except Exception:
        sym = None
    if sym is not None:  # don't cache failures: Yahoo may just have been unreachable
        _mf_symbol_cache[isin] = sym
    return sym


def _mf_nav_yahoo(isin: str) -> dict:
    """Fallback: fetch latest and previous end-of-day NAV from Yahoo Finance."""
    out = {"isin": isin, "symbol": None, "nav": None}
    sym = resolve_mf_symbol(isin)
    if not sym:
        return out
    out["symbol"] = sym
    try:
        closes = yf.Ticker(sym).history(period="10d")["Close"].dropna()
    except Exception:
        return out
    if closes.empty:
        return out
    nav = _f(closes.iloc[-1])
    prev = _f(closes.iloc[-2]) if len(closes) > 1 else None
    return _build_mf_payload(isin, sym, nav, prev, closes.index[-1].date().isoformat())


def _mf_nav(isin: str) -> dict:
    """Latest and previous end-of-day NAV for one fund (AMFI primary, Yahoo fallback)."""

    def load():
        amfi_res = _mf_nav_amfi(isin)
        if amfi_res and amfi_res.get("nav") is not None:
            return amfi_res
        return _mf_nav_yahoo(isin)

    # NAVs change once a day, so cache for an hour (misses are retried sooner)
    res = _cached(f"mf:{isin}", 3600, load)
    if res.get("nav") is None:
        with _lock:
            _cache.pop(f"mf:{isin}", None)
    return res


def mf_navs(isins: list[str]) -> list[dict]:
    """Latest NAV per unique ISIN, in request order. End-of-day data, not intraday."""
    unique = list(dict.fromkeys(i.strip().upper() for i in isins if i and i.strip()))
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(_mf_nav, unique))


def overview() -> list[dict]:
    def load():
        syms = [s for s, _ in INDICES]
        try:
            hist = yf.download(
                syms,
                period="1mo",
                interval="1d",
                progress=False,
                auto_adjust=False,
                group_by="ticker",
                threads=True,
            )
        except Exception:
            hist = None

        def one(item):
            sym, name = item
            closes: list[float] = []
            try:
                closes = [c for c in (_f(x) for x in hist[sym]["Close"].tolist()) if c is not None]
            except Exception:
                pass
            q = _quote(sym)
            price = (
                q.get("price") if q.get("price") is not None else (closes[-1] if closes else None)
            )
            prev = (
                q.get("prev_close")
                if q.get("prev_close") is not None
                else (closes[-2] if len(closes) > 1 else None)
            )
            return {
                "symbol": sym,
                "name": name,
                "price": price,
                "change": (price - prev) if price is not None and prev else None,
                "change_pct": ((price / prev - 1) * 100) if price is not None and prev else None,
                "spark": closes[-22:],
            }

        with ThreadPoolExecutor(max_workers=7) as ex:
            return list(ex.map(one, INDICES))

    return _cached("overview", 120, load)


def news(symbols: list[str], limit: int = 12) -> list[dict]:
    def load():
        out, seen = [], set()

        def one(sym):
            try:
                return yf.Ticker(sym).news or []
            except Exception:
                return []

        with ThreadPoolExecutor(max_workers=6) as ex:
            batches = list(ex.map(one, symbols))
        for sym, items in zip(symbols, batches):
            for it in items:
                c = it.get("content") or it
                title = c.get("title")
                if not title or title in seen:
                    continue
                seen.add(title)
                url = (c.get("canonicalUrl") or c.get("clickThroughUrl") or {}).get("url") or c.get(
                    "link"
                )
                out.append(
                    {
                        "title": title,
                        "publisher": (c.get("provider") or {}).get("displayName")
                        or c.get("publisher"),
                        "url": url,
                        "time": c.get("pubDate") or c.get("providerPublishTime"),
                        "symbol": sym,
                    }
                )
        out.sort(key=lambda x: str(x["time"] or ""), reverse=True)
        return out[:limit]

    return _cached("news:" + ",".join(sorted(symbols)), 300, load)
