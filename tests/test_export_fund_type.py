"""The Excel/CSV export never guesses a mutual fund's category: a fund whose type is unknown
(not found in the ISIN database) is left blank instead of being shown as EQUITY."""

from __future__ import annotations

from excel_exporter import build_export_data


def _types(parsed: dict) -> dict[str, str]:
    return {r["isin"]: r["type"] for r in build_export_data(parsed)["mf_rows"]}


def test_demat_fund_type_blank_when_unknown():
    parsed = {
        "file_type": "CDSL",
        "accounts": [
            {
                "name": "Mutual Fund Folios",
                "type": "Mutual Fund Folios",
                "mutual_funds": [
                    {
                        "isin": "INF846K01DP8",
                        "name": "Known",
                        "balance": "10",
                        "nav": "50",
                        "value": "500",
                        "type": "EQUITY",
                    },
                    {
                        "isin": "INF000X01AB1",
                        "name": "Unknown",
                        "balance": "10",
                        "nav": "50",
                        "value": "500",
                    },
                ],
            }
        ],
    }
    assert _types(parsed) == {"INF846K01DP8": "EQUITY", "INF000X01AB1": ""}


def test_rta_scheme_type_blank_when_unknown():
    parsed = {
        "file_type": "CAMS",
        "folios": [
            {
                "folio": "123/4",
                "amc": "Some AMC",
                "schemes": [
                    {
                        "scheme": "Debt Fund",
                        "isin": "INF000X01CD2",
                        "type": "DEBT",
                        "close": "5",
                        "valuation": {"nav": "10", "value": "50"},
                    },
                    {
                        "scheme": "No Type Fund",
                        "isin": "INF000X01EF3",
                        "close": "5",
                        "valuation": {"nav": "10", "value": "50"},
                    },
                ],
            }
        ],
    }
    assert _types(parsed) == {"INF000X01CD2": "DEBT", "INF000X01EF3": ""}


def test_aifs_listed_apart_from_demat_total():
    parsed = {
        "file_type": "NSDL",
        "accounts": [
            {
                "name": "ICICI BANK LIMITED",
                "type": "NSDL Demat Account",
                "dp_id": "IN302902",
                "client_id": "49493745",
                "equities": [
                    {
                        "isin": "INE002A01018",
                        "name": "Reliance",
                        "num_shares": "10",
                        "value": "1000",
                    }
                ],
                "mutual_funds": [],
                "aifs": [
                    {
                        "isin": "INF0UKC22372",
                        "name": "Singularity Equity Fund I",
                        "balance": "200",
                        "nav": "110457.13",
                        "value": "22091425.60",
                    }
                ],
            }
        ],
    }
    ex = build_export_data(parsed)
    assert [r["category"] for r in ex["demat_rows"]] == ["equities", "aif"]
    assert ex["totals"]["demat_value"] == "1000"
    assert ex["totals"]["aif_value"] == "22091425.60"
    assert ex["totals"]["total_portfolio_value"] == "22092425.60"
    cats = {row[0]: row[1:] for row in ex["category_table"][1:]}
    assert cats["Demat"] == ["1000", 1] and cats["AIF"] == ["22091425.60", 1]
    assert ex["mf_rows"] == []
