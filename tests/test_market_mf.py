"""Unit tests for AMFI-primary mutual fund NAV lookups in market.py."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import market  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_market_caches():
    market._cache.clear()
    market._amfi_code_cache.clear()
    market._mf_symbol_cache.clear()
    yield
    market._cache.clear()
    market._amfi_code_cache.clear()
    market._mf_symbol_cache.clear()


def test_mf_nav_uses_amfi_primary_and_formats_iso_date(monkeypatch):
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.direct_isin_lookup.return_value = [{"amfi_code": 119551}]
    monkeypatch.setattr(market, "MFISINDb", lambda: fake_db)

    fake_mf = MagicMock()
    fake_mf.get_scheme_historical_nav.return_value = {
        "data": [
            {"date": "02-12-2026", "nav": "107.29150"},
            {"date": "01-12-2026", "nav": "107.32780"},
        ]
    }
    monkeypatch.setattr(market, "_get_mftool", lambda: fake_mf)
    monkeypatch.setattr(
        market, "_mf_nav_yahoo", lambda _isin: pytest.fail("Yahoo fallback should not run")
    )

    res = market.mf_navs(["inf204k01zt4", "INF204K01ZT4"])
    assert len(res) == 1
    row = res[0]
    assert row["isin"] == "INF204K01ZT4"
    assert row["symbol"] == "AMFI:119551"
    assert row["nav"] == pytest.approx(107.2915)
    assert row["prev_nav"] == pytest.approx(107.3278)
    assert row["nav_date"] == "2026-12-02"
    assert row["change"] == pytest.approx(107.2915 - 107.3278)
    assert row["change_pct"] == pytest.approx((107.2915 / 107.3278 - 1) * 100)


def test_mf_nav_skips_non_numeric_amfi_rows(monkeypatch):
    monkeypatch.setattr(market, "_resolve_amfi_code", lambda _isin: "119551")

    fake_mf = MagicMock()
    fake_mf.get_scheme_historical_nav.return_value = {
        "data": [
            {"date": "03-12-2026", "nav": "N.A."},
            {"date": "02-12-2026", "nav": "105.00"},
            {"date": "01-12-2026", "nav": "100.00"},
        ]
    }
    monkeypatch.setattr(market, "_get_mftool", lambda: fake_mf)

    row = market.mf_navs(["INF000000001"])[0]
    assert row["nav"] == pytest.approx(105.0)
    assert row["prev_nav"] == pytest.approx(100.0)
    assert row["nav_date"] == "2026-12-02"
    assert row["change_pct"] == pytest.approx(5.0)


def test_mf_nav_falls_back_to_yahoo_when_amfi_unavailable(monkeypatch):
    monkeypatch.setattr(market, "_resolve_amfi_code", lambda _isin: None)
    monkeypatch.setattr(market, "resolve_mf_symbol", lambda _isin: "0P0000XVTL.BO")

    idx = pd.to_datetime(["2026-12-01", "2026-12-02"])
    fake_ticker = MagicMock()
    fake_ticker.history.return_value = pd.DataFrame({"Close": [100.0, 102.0]}, index=idx)
    monkeypatch.setattr(market.yf, "Ticker", lambda _sym: fake_ticker)

    row = market.mf_navs(["INF999999999"])[0]
    assert row["symbol"] == "0P0000XVTL.BO"
    assert row["nav"] == pytest.approx(102.0)
    assert row["prev_nav"] == pytest.approx(100.0)
    assert row["nav_date"] == "2026-12-02"
    assert row["change_pct"] == pytest.approx(2.0)


def test_mf_nav_falls_back_to_yahoo_on_mftool_error(monkeypatch):
    monkeypatch.setattr(market, "_resolve_amfi_code", lambda _isin: "119551")

    fake_mf = MagicMock()
    fake_mf.get_scheme_historical_nav.side_effect = RuntimeError("AMFI timeout")
    monkeypatch.setattr(market, "_get_mftool", lambda: fake_mf)
    monkeypatch.setattr(
        market,
        "_mf_nav_yahoo",
        lambda isin: {
            "isin": isin,
            "symbol": "0P0000FALL.BO",
            "nav": 50.0,
            "prev_nav": 49.0,
            "nav_date": "2026-12-02",
            "change": 1.0,
            "change_pct": 100 / 49,
        },
    )

    row = market.mf_navs(["INF111111111"])[0]
    assert row["symbol"] == "0P0000FALL.BO"
    assert row["nav"] == pytest.approx(50.0)


def test_mf_nav_does_not_cache_missing_nav(monkeypatch):
    monkeypatch.setattr(market, "_resolve_amfi_code", lambda _isin: None)
    monkeypatch.setattr(market, "resolve_mf_symbol", lambda _isin: None)

    row = market.mf_navs(["INF222222222"])[0]
    assert row["nav"] is None
    assert "mf:INF222222222" not in market._cache
