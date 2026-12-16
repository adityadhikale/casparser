"""Portfolio review routes (api/review.py): holdings checks, the job flow and expiry, and one real
in-memory pipeline run (Step A) against a small local Universal Sheet. No network: no Google, Gemini or
Tavily keys are used."""

from __future__ import annotations

import time
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from api import review
from api.main import app

PipelineError = review.PipelineError

ENV_KEYS = (
    "NARRATIVE_PROVIDER",
    "NARRATIVE_API_KEY",
    "NARRATIVE_MODEL",
    "UNIVERSAL_SHEET_ID",
    "GOOGLE_CREDENTIALS_FILE",
    "GOOGLE_CREDENTIALS_JSON",
    "TAVILY_API_KEY",
    "CREST_HOSTED",
    "CREST_DECK_TEMPLATE",
)
RELIANCE, TCS = "INE002A01018", "INE467B01029"


def body(**kw) -> dict:
    b = {
        "client": "Sample Client",
        "asof": "30/11/2026",
        "step": "portfolio",
        "holdings": [
            {"isin": RELIANCE, "name": "Reliance", "quantity": 10, "average_price": 1200},
            {"isin": TCS, "name": "TCS", "quantity": 5, "average_price": 3500},
        ],
    }
    b.update(kw)
    return b


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)


# --------------------------------------------------------------------------- holdings
def test_holdings_built_and_family_rows_merged_at_weighted_average():
    b = body(
        holdings=[
            {
                "isin": RELIANCE,
                "quantity": 10,
                "average_price": 1000,
                "owner": "A",
                "price_source": "typed",
            },
            {"isin": RELIANCE, "quantity": 30, "average_price": 1400, "owner": "B"},
            {"isin": TCS, "symbol": "TCS", "quantity": 5, "average_price": 3500},
        ]
    )
    hf = review.build_holdings_file(review.ReviewIn(**b))
    assert (hf.client, hf.asof) == ("Sample Client", "30/11/2026")
    rel = next(h for h in hf.holdings if h.isin == RELIANCE)
    assert (rel.quantity, rel.avg_price) == (40, 1300)  # (10*1000 + 30*1400) / 40
    assert rel.source_rows == [5, 6]  # rows in Raw_Holdings
    assert hf.raw_rows[3] == review.RAW_HEADER
    assert hf.raw_rows[4] == ["A", RELIANCE, None, None, 10, 1000, "typed"]
    assert any("merged at the weighted average" in n for n in hf.notes)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"client": "  "}, "client name is blank"),
        ({"asof": "2026-11-30"}, "not a date"),
        ({"holdings": []}, "No holdings"),
        (
            {"holdings": [{"isin": RELIANCE, "quantity": 10}]},
            "cost per share must be a number above 0",
        ),
        ({"holdings": [{"isin": RELIANCE, "quantity": 10, "average_price": 0}]}, "found 0"),
        ({"holdings": [{"isin": "XYZ", "quantity": 1, "average_price": 1}]}, "is not an ISIN"),
        ({"holdings": [{"name": "No id", "quantity": 1, "average_price": 1}]}, "no ISIN or symbol"),
    ],
)
def test_holdings_never_filled_in(change, message):
    with pytest.raises(PipelineError, match=message):
        review.build_holdings_file(review.ReviewIn(**body(**change)))


# --------------------------------------------------------------------------- jobs
@pytest.fixture
def client(monkeypatch, tmp_path):
    seen = {}

    def fake_runner(job, folder, progress):
        seen["holdings"] = (folder / job["filename"]).read_text(encoding="utf-8")
        progress("excel")
        files = folder / "files"
        files.mkdir()
        (files / "Sample_Portfolio.xlsx").write_bytes(b"xlsx")
        (folder / job["filename"]).unlink()
        return {
            "status": "PASSED",
            "client": "Sample Client",
            "period": "Q2 FY27",
            "files": [{"kind": "excel", "name": "Sample_Portfolio.xlsx", "size": 4}],
        }

    jobs = review.ReviewJobs(runner=fake_runner, jobs_dir=tmp_path / "jobs")
    review.set_jobs(jobs)
    c = TestClient(app)
    yield c, jobs, seen
    review.set_jobs(None)


def wait_done(c, jid):
    for _ in range(100):
        j = c.get(f"/api/review/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_run_and_download_then_expire(client):
    c, jobs, seen = client
    r = c.post("/api/review/jobs", json=body())
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    j = wait_done(c, jid)
    assert j["status"] == "done" and j["result"]["files"][0]["name"] == "Sample_Portfolio.xlsx"
    assert RELIANCE in seen["holdings"]
    assert not (
        jobs.jobs.dir / jid / "holdings.json"
    ).exists()  # the holdings are gone after the run
    d = c.get(f"/api/review/jobs/{jid}/files/Sample_Portfolio.xlsx")
    assert d.status_code == 200 and d.content == b"xlsx"
    assert c.get(f"/api/review/jobs/{jid}/files/other.xlsx").status_code == 404
    events = c.get(f"/api/review/jobs/{jid}/events")
    assert '"status": "done"' in events.text

    jobs.keep = 0  # expire now
    jobs.sweep()
    assert not (jobs.jobs.dir / jid).exists()
    assert c.get(f"/api/review/jobs/{jid}").status_code == 404


def test_bad_holdings_rejected_before_queueing(client):
    c, jobs, _ = client
    bad = body(holdings=[{"isin": RELIANCE, "name": "Reliance", "quantity": 10}])
    r = c.post("/api/review/jobs", json=bad)
    assert r.status_code == 422 and "cost per share" in r.json()["detail"]
    assert jobs.jobs.list() == []


# --------------------------------------------------------------------------- real pipeline, in memory
def _universal(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Universal"
    ws.append(
        [
            "Name",
            "Ticker",
            "ISIN",
            "Sector",
            "Market Cap (Cr)",
            "CMP",
            "Views",
            "Result Line",
            "Rating",
            "Sentiment",
            "Management Commentary",
            "Q Result Period",
        ]
    )
    ws.append(
        [
            "Reliance Industries Ltd",
            "NSE:RELIANCE",
            RELIANCE,
            "Oil & Gas",
            1900000,
            1400,
            "Hold",
            "Rev +5% YoY; PAT +8% YoY",
            "Good",
            "Neutral",
            "Steady quarter",
            "Q2 FY27",
        ]
    )
    ws.append(
        [
            "Tata Consultancy Services Ltd",
            "NSE:TCS",
            TCS,
            "IT Services",
            1300000,
            3600,
            "Buy",
            "Rev +6% YoY; PAT +7% YoY",
            "Good",
            "Bullish",
            "Deal wins strong",
            "Q2 FY27",
        ]
    )
    wb.save(path)
    return path


def test_in_memory_run_keeps_client_files_in_work_dir(tmp_path):
    from crest.pipeline import run

    hf = review.build_holdings_file(review.ReviewIn(**body()))
    runs, work = tmp_path / "runs", tmp_path / "job" / "work"
    res = run(
        period="Q2FY27",
        universal=_universal(tmp_path / "uni.xlsx"),
        holdings=hf,
        runs_dir=runs,
        work_dir=work,
        step="portfolio",
        render_png=False,
    )
    assert res.status.startswith("PASSED"), res.notes
    assert res.info["holdings_kind"] == "CAS holdings"
    excel = Path(res.outputs["excel"])
    assert work in excel.parents
    wb = openpyxl.load_workbook(excel)
    raw = [list(r) for r in wb["Raw_Holdings"].iter_rows(values_only=True)]
    assert raw[3][:6] == review.RAW_HEADER[:6] and raw[4][1] == RELIANCE
    # client name appears only under the work folder; the runs folder holds the shared snapshot only
    assert not any("Sample Client" in str(p) for p in runs.rglob("*"))


# --------------------------------------------------------------------------- cost file
def _xlsx_bytes(rows) -> bytes:
    import io

    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_cost_file_broker_export_with_title_rows():
    data = _xlsx_bytes(
        [
            ["Holdings statement as on 2026-11-30"],
            [],
            [
                "Symbol",
                "ISIN",
                "Sector",
                "Quantity Available",
                "Quantity Long Term",
                "Average Price",
            ],
            ["RELIANCE-EQ", RELIANCE, "Energy", 10, 10, "1,200.50"],
            ["TCS", TCS, "IT", 5, 5, 0],  # no usable price: skipped, never filled in
            ["", "", "", "", "", ""],
        ]
    )
    out = review.read_cost_file("holdings.xlsx", data)
    assert out["rows"] == [
        {
            "isin": RELIANCE,
            "symbol": "RELIANCE",
            "name": "",
            "owner": "",
            "quantity": 10.0,
            "average_price": 1200.5,
        }
    ]
    assert out["skipped"] == 1


def test_cost_file_csv_by_symbol_and_route(client):
    c, _, _ = client
    csv = b"Instrument,Qty.,Avg. cost\nTCS,5,3500\n"
    r = c.post("/api/review/cost-file", files={"file": ("costs.csv", csv, "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0] | {"name": ""} == {
        "owner": "",
        "isin": "",
        "symbol": "TCS",
        "name": "",
        "quantity": 5.0,
        "average_price": 3500.0,
    }
    bad = c.post("/api/review/cost-file", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")})
    assert bad.status_code == 422 and "no header row" in bad.json()["detail"]
    pdf = c.post("/api/review/cost-file", files={"file": ("x.pdf", b"%PDF", "application/pdf")})
    assert pdf.status_code == 422


def test_cost_file_with_cost_price_heading():
    out = review.read_cost_file("c.csv", b"ISIN,Qty,Cost Price\nINE002A01018,10,1210\n")
    assert out["rows"][0]["average_price"] == 1210.0


def _fill_template(data: bytes, costs: dict[str, float]) -> bytes:
    import io

    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data))
    ws = wb.active
    head = [c.value for c in ws[4]]
    isin_c, cost_c = head.index("ISIN") + 1, head.index("Cost per share (₹)") + 1
    for r in range(5, ws.max_row + 1):
        isin = ws.cell(row=r, column=isin_c).value
        if isin in costs:
            ws.cell(row=r, column=cost_c, value=costs[isin])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_cost_template_round_trip():
    rows = [
        review.TemplateRow(isin="INE002A01018", symbol="RELIANCE", name="Reliance", quantity=10),
        review.TemplateRow(isin="INE467B01029", symbol="TCS", name="TCS", quantity=5),
    ]
    data = _fill_template(review.build_cost_template("A Client", rows), {"INE002A01018": 1210.5})
    out = review.read_cost_file("Cost per share - A Client.xlsx", data)
    assert [(r["isin"], r["average_price"], r["quantity"]) for r in out["rows"]] == [
        ("INE002A01018", 1210.5, 10)
    ]
    assert out["skipped"] == 1  # TCS left empty: skipped, never filled in
    assert "owner" not in out["columns"]


def test_cost_template_family_has_owner_column():
    rows = [
        review.TemplateRow(owner="Asha", isin="INE002A01018", symbol="RELIANCE", quantity=10),
        review.TemplateRow(owner="Ravi", isin="INE002A01018", symbol="RELIANCE", quantity=4),
    ]
    data = review.build_cost_template("Family", rows)
    import io

    import openpyxl

    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    ws.cell(row=5, column=6, value=1000)
    ws.cell(row=6, column=6, value=1500)
    buf = io.BytesIO()
    ws.parent.save(buf)
    out = review.read_cost_file("f.xlsx", buf.getvalue())
    assert [(r["owner"], r["average_price"]) for r in out["rows"]] == [
        ("Asha", 1000),
        ("Ravi", 1500),
    ]


def test_cost_template_endpoint(client):
    c, _, _ = client
    r = c.post(
        "/api/review/cost-template",
        json={
            "client": "A/Client",
            "rows": [{"isin": "INE002A01018", "name": "Reliance", "quantity": 1}],
        },
    )
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "Cost per share - AClient.xlsx" in r.headers["content-disposition"]
    assert c.post("/api/review/cost-template", json={"rows": []}).status_code == 422
