"""Portfolio review: the Portfolio Excel and the quarterly review deck, made from CAS holdings.

The generator itself is the ``crest`` package in ``review/`` (kept identical to its own repo apart from
small, marked additions). This module is the platform's side of it:

    GET  /api/review/status                     what is configured (booleans only) and the queue length
    POST /api/review/jobs                       start a run: client, as-on date, step, holdings (JSON)
    GET  /api/review/jobs/{id}                  one run: status, live stage, and when done its checks and files
    GET  /api/review/jobs/{id}/events           the same, pushed as server-sent events while the run works
    GET  /api/review/jobs/{id}/files/{name}     download a result file

Runs are queued and made one at a time (the run writes back to the Universal Sheet). Nothing a client's
statement contains is kept: every run works in a temporary folder that is deleted when the run's files
expire (REVIEW_KEEP_MINUTES, default 60). Only the per-stock AI caches and Universal Sheet snapshots,
which hold no client data, are kept under review/runs/.

No login: like the rest of the platform, these routes are open to whoever can reach the server.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

REVIEW_ROOT = Path(__file__).resolve().parent.parent / "review"
if str(REVIEW_ROOT) not in sys.path:
    sys.path.insert(0, str(REVIEW_ROOT))

from crest.holdings import ISIN_RE, Holding, HoldingsFile, Merger  # noqa: E402
from crest.util import PipelineError, normalize_symbol  # noqa: E402

# per-period AI caches and Universal Sheet snapshots (no client data)
RUNS_DIR = REVIEW_ROOT / "runs"
JOBS_DIR = Path(tempfile.gettempdir()) / "crest-review-jobs"
MAX_HOLDINGS = 500
RAW_HEADER = [
    "Owner",
    "ISIN",
    "Symbol",
    "Company Name",
    "Quantity",
    "Cost per share",
    "Cost source",
]


# --------------------------------------------------------------------------- holdings
class HoldingIn(BaseModel):
    isin: str = ""
    symbol: str = ""
    name: str = ""
    quantity: float | None = None
    average_price: float | None = None
    owner: str = ""
    price_source: str = ""  # e.g. "typed", "cost file <name>"


class ReviewIn(BaseModel):
    client: str
    asof: str  # dd/mm/yyyy
    step: Literal["portfolio", "deck", "both"] = "both"
    holdings: list[HoldingIn]


def _label(h: HoldingIn, i: int) -> str:
    who = f" ({h.owner})" if h.owner else ""
    return f"Holding {i} '{h.name or h.symbol or h.isin or '?'}'{who}"


def build_holdings_file(body: ReviewIn) -> HoldingsFile:
    """The run's holdings, checked as strictly as the holdings template: every row needs an ISIN or a
    symbol, a quantity above 0 and a cost per share above 0. Nothing is assumed or filled in. Raises
    PipelineError listing every problem. Raw_Holdings in the Excel shows exactly what was submitted."""
    errors: list[str] = []
    client = re.sub(r"\s+", " ", body.client or "").strip()
    if not client:
        errors.append("The client name is blank.")
    asof = (body.asof or "").strip()
    try:
        asof = datetime.strptime(asof, "%d/%m/%Y").strftime("%d/%m/%Y")
    except ValueError:
        errors.append(f"The as-on date '{asof}' is not a date in dd/mm/yyyy form.")
    if not body.holdings:
        errors.append("No holdings were sent.")
    if len(body.holdings) > MAX_HOLDINGS:
        errors.append(f"Too many holdings ({len(body.holdings)}); the limit is {MAX_HOLDINGS}.")

    raw_rows: list[list] = [["Client Name", client], ["As On Date", asof], [], RAW_HEADER]
    first_row = len(raw_rows) + 1  # 1-based row of the first holding in Raw_Holdings
    notes: list[str] = []
    merger = Merger(notes)
    for i, h in enumerate(body.holdings, start=1):
        isin = h.isin.strip().upper() or None
        sym = h.symbol.strip() or None
        name = h.name.strip() or None
        raw_rows.append(
            [h.owner, isin, sym, name, h.quantity, h.average_price, h.price_source or None]
        )
        ok = True
        if not isin and not sym:
            errors.append(f"{_label(h, i)}: no ISIN or symbol.")
            ok = False
        if isin and not ISIN_RE.match(isin):
            errors.append(f"{_label(h, i)}: '{isin}' is not an ISIN.")
            ok = False
        for field, v in (("quantity", h.quantity), ("cost per share", h.average_price)):
            if v is None or v <= 0:
                errors.append(
                    f"{_label(h, i)}: the {field} must be a number above 0 "
                    f"(found {'nothing' if v is None else v})."
                )
                ok = False
        if ok:
            merger.add(
                Holding(
                    normalize_symbol(sym or isin),
                    sym or isin,
                    float(h.quantity),
                    float(h.average_price),
                    name,
                    [first_row + i - 1],
                    isin,
                )
            )
    if errors:
        shown = errors[:20] + ([f"... and {len(errors) - 20} more"] if len(errors) > 20 else [])
        raise PipelineError(" ".join(shown))
    return HoldingsFile(client, asof, "CAS holdings", raw_rows, merger.holdings, notes)


# --------------------------------------------------------------------------- one run
def run_review(job: dict, folder: Path, progress) -> dict:
    """The real runner: one pipeline run from the job's holdings.json. Returns the run summary."""
    from crest.api import detect_period, summarise
    from crest.pipeline import run
    from crest.sheet_source import open_universal
    from crest.util import deck_template_path, load_env

    try:
        body = ReviewIn.model_validate_json((folder / job["filename"]).read_text(encoding="utf-8"))
        hf = build_holdings_file(body)
        progress("sheet")
        us = open_universal(load_env(), runs_dir=RUNS_DIR)
        period = detect_period(us)
        res = run(
            period=period,
            universal=us,
            holdings=hf,
            template=deck_template_path(),
            runs_dir=RUNS_DIR,
            work_dir=folder / "work",
            publish_dir=None,
            render_png=False,  # PNG/PDF render needs LibreOffice and pymupdf; PPT only for now
            step=body.step,
            progress=progress,
        )
        return summarise(res, folder)
    finally:  # the holdings and the run folder are not needed once the result files are copied
        (folder / job["filename"]).unlink(missing_ok=True)
        shutil.rmtree(folder / "work", ignore_errors=True)


# --------------------------------------------------------------------------- jobs
class ReviewJobs:
    """The generator's job queue (one worker, one run at a time) in a temporary folder, with expiry."""

    def __init__(
        self, runner=run_review, jobs_dir: Path = JOBS_DIR, keep_minutes: float | None = None
    ):
        from crest.api import Jobs

        shutil.rmtree(jobs_dir, ignore_errors=True)  # runs left over from an earlier server process
        jobs_dir.mkdir(parents=True, exist_ok=True)
        self.keep = 60 * (
            keep_minutes
            if keep_minutes is not None
            else float(os.environ.get("REVIEW_KEEP_MINUTES") or 60)
        )
        self.jobs = Jobs(jobs_dir, runner)

    def sweep(self) -> None:
        """Delete runs whose files have expired (their folder and their record)."""
        now = datetime.now().astimezone()
        with self.jobs.lock:
            for jid, j in list(self.jobs.jobs.items()):
                if j["status"] not in ("done", "failed") or not j.get("finished"):
                    continue
                if (now - datetime.fromisoformat(j["finished"])).total_seconds() >= self.keep:
                    self.jobs.jobs.pop(jid, None)
                    shutil.rmtree(self.jobs.dir / jid, ignore_errors=True)


_jobs: ReviewJobs | None = None
_jobs_lock = threading.Lock()


def get_jobs() -> ReviewJobs:
    global _jobs
    with _jobs_lock:
        if _jobs is None:
            _jobs = ReviewJobs()
        return _jobs


def set_jobs(jobs: ReviewJobs | None) -> None:
    """Tests: use a ReviewJobs with a fake runner."""
    global _jobs
    _jobs = jobs


router = APIRouter(prefix="/api/review")


@router.get("/status")
def status():
    from crest.api import libreoffice_found
    from crest.narrative_api import resolve_ai
    from crest.util import deck_template_path, hosted, load_env

    env = load_env()
    jobs = get_jobs()
    jobs.sweep()
    return {
        "google": bool((env.get("UNIVERSAL_SHEET_ID") or "").strip()),
        "ai": bool(resolve_ai(env)),
        "web_search": bool(env.get("TAVILY_API_KEY")),
        "deck_template": deck_template_path().exists(),
        "libreoffice": libreoffice_found(),
        "hosted": hosted(),
        "queue": jobs.jobs.queued(),
    }


@router.post("/jobs", status_code=201)
def start(body: ReviewIn):
    try:
        build_holdings_file(body)  # say what to fix now, not after the run has queued
    except PipelineError as exc:
        raise HTTPException(422, str(exc)) from exc
    jobs = get_jobs()
    jobs.sweep()
    return jobs.jobs.add("holdings.json", body.model_dump_json().encode("utf-8"), body.step)


def _job(jid: str) -> dict:
    j = get_jobs().jobs.get(jid)
    if j is None:
        raise HTTPException(404, "No such run (finished runs are removed after a while).")
    return j


@router.get("/jobs/{jid}")
def one(jid: str):
    get_jobs().sweep()
    return _job(jid)


@router.get("/jobs/{jid}/events")
async def events(jid: str):
    _job(jid)
    jobs = get_jobs().jobs

    async def stream():
        version = -1
        while True:
            j = jobs.get(jid)
            if j is None:
                return
            if j["version"] != version:
                version = j["version"]
                yield f"data: {json.dumps(j, ensure_ascii=False)}\n\n"
                if j["status"] in ("done", "failed"):
                    return
            changed = await asyncio.to_thread(jobs.wait_change, jid, version, 15.0)
            if not changed:
                yield ": keep-alive\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/jobs/{jid}/files/{name}")
def download(jid: str, name: str):
    j = _job(jid)
    if not j.get("result") or name not in {f["name"] for f in j["result"]["files"]}:
        raise HTTPException(404, "No such file in this run.")
    path = get_jobs().jobs.dir / jid / "files" / name
    if not path.is_file():
        raise HTTPException(404, "That file has expired. Run the review again.")
    return FileResponse(path, filename=name)


# --------------------------------------------------------------------------- cost file
MAX_COST_FILE = 10 * 1024 * 1024
_QTY_EXACT = {"qty", "quantity", "quantity available", "total quantity", "net qty", "total qty"}
_COST = {"cost per share", "cost price", "buy price", "purchase price", "unit cost", "cost"}
_SYMBOL = {
    "symbol",
    "trading symbol",
    "tradingsymbol",
    "scrip",
    "scrip code",
    "scrip name",
    "stock symbol",
    "nse symbol",
    "ticker",
    "instrument",
}


def _hdr(v) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(v or "").lower()).strip()


def _cost_columns(header: list) -> dict[str, int]:
    """Column index per field, from one header row. Empty when this is not the header row."""
    h = [_hdr(v) for v in header]
    col: dict[str, int] = {}
    for i, v in enumerate(h):
        if not v:
            continue
        if "isin" in v.split() and "isin" not in col:
            col["isin"] = i
        elif v in _SYMBOL and "symbol" not in col:
            col["symbol"] = i
        elif (
            "avg" in v.split() or "average" in v.split() or v in _COST
        ) and "average_price" not in col:
            col["average_price"] = i
        elif v in ("owner", "member", "holder") and "owner" not in col:
            col["owner"] = i
        elif v in _QTY_EXACT and "quantity" not in col:
            col["quantity"] = i
        elif ("name" in v.split() or v in ("company", "security", "stock")) and "name" not in col:
            col["name"] = i
    if "quantity" not in col:  # e.g. 'Quantity Long Term' when there is no plain 'Quantity'
        q = [i for i, v in enumerate(h) if v.startswith(("qty", "quantity"))]
        if q:
            col["quantity"] = q[0]
    ok = "average_price" in col and ("isin" in col or "symbol" in col)
    return col if ok else {}


def _sheet_rows(name: str, data: bytes) -> list[list]:
    import csv
    import io

    if name.lower().endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        return [list(r) for r in csv.reader(io.StringIO(text))]
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:  # the first sheet that has a recognisable header
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if any(_cost_columns(r) for r in rows[:30]):
                return rows
        return []
    finally:
        wb.close()


def read_cost_file(name: str, data: bytes) -> dict:
    """A broker holdings / cost file -> {rows: [{isin, symbol, name, quantity, average_price}], ...}.
    Rows without a cost per share above 0 are skipped and counted, never filled in."""
    from crest.util import to_number

    if not name.lower().endswith((".xlsx", ".xlsm", ".csv")):
        raise PipelineError("Upload the cost file as .xlsx or .csv.")
    try:
        rows = _sheet_rows(name, data)
    except Exception as exc:  # noqa: BLE001 - corrupt / not really that kind of file
        raise PipelineError(f"{name} could not be read ({exc}).") from exc
    head = next(((i, c) for i, r in enumerate(rows[:30]) if (c := _cost_columns(r))), None)
    if head is None:
        raise PipelineError(
            f"{name}: no header row with a cost per share (average price) column and an ISIN or symbol column "
            "was found in the first 30 rows."
        )
    start, col = head
    out, skipped = [], 0

    def get(r, k):
        return r[col[k]] if k in col and col[k] < len(r) else None

    for r in rows[start + 1 :]:
        isin = str(get(r, "isin") or "").strip().upper()
        sym = str(get(r, "symbol") or "").strip()
        if not isin and not sym:
            continue
        price = to_number(get(r, "average_price"))
        if price is None or price <= 0:
            skipped += 1
            continue
        out.append(
            {
                "isin": isin if ISIN_RE.match(isin) else "",
                "symbol": normalize_symbol(sym) if sym else "",
                "name": str(get(r, "name") or "").strip(),
                "owner": str(get(r, "owner") or "").strip(),
                "quantity": to_number(get(r, "quantity")),
                "average_price": price,
            }
        )
    return {"file": name, "rows": out, "skipped": skipped, "columns": sorted(col)}


@router.post("/cost-file")
async def cost_file(file: UploadFile = File(...)):
    data = await file.read(MAX_COST_FILE + 1)
    if len(data) > MAX_COST_FILE:
        raise HTTPException(413, "The cost file is larger than 10 MB.")
    try:
        return read_cost_file(Path(file.filename or "cost.xlsx").name, data)
    except PipelineError as exc:
        raise HTTPException(422, str(exc)) from exc


# --------------------------------------------------------------------------- cost file template
class TemplateRow(BaseModel):
    owner: str = ""
    isin: str = ""
    symbol: str = ""
    name: str = ""
    quantity: float = 0


class TemplateIn(BaseModel):
    client: str = ""
    rows: list[TemplateRow]


def build_cost_template(client: str, rows: list[TemplateRow]) -> bytes:
    """An .xlsx listing the statement's equity holdings with an empty Cost per share column, in the
    layout read_cost_file reads back. The Owner column is there only for a family statement."""
    import io

    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    family = len({r.owner for r in rows}) > 1
    headers = (["Owner"] if family else []) + [
        "ISIN",
        "Symbol",
        "Company Name",
        "Quantity",
        "Cost per share (₹)",
    ]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cost per share"
    ws["A1"] = f"Cost per share{f' · {client}' if client else ''}"
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = (
        "Fill the yellow column with what was paid for one share on average (from the broker's "
        "holdings or contract notes). Leave a cell empty if it is not known: nothing is guessed. "
        "Do not change the other columns."
    )
    ws["A2"].font = Font(italic=True, color="595959")
    head = 4
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=head, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", start_color="1F3864")
        cell.alignment = Alignment(horizontal="center")
    fill = PatternFill("solid", start_color="FFF2CC")
    for i, r in enumerate(rows, head + 1):
        vals = ([r.owner] if family else []) + [r.isin, r.symbol, r.name, r.quantity]
        for c, v in enumerate(vals, 1):
            ws.cell(row=i, column=c, value=v)
        ws.cell(row=i, column=len(vals)).number_format = "#,##0.###"
        cost = ws.cell(row=i, column=len(vals) + 1)
        cost.fill = fill
        cost.number_format = "#,##0.00"
    widths = ([22] if family else []) + [15, 14, 44, 12, 18]
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@router.post("/cost-template")
def cost_template(body: TemplateIn):
    if not body.rows:
        raise HTTPException(422, "There are no equity holdings to put in the template.")
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", body.client).strip() or "client"
    return Response(
        build_cost_template(body.client.strip(), body.rows),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Cost per share - {safe}.xlsx"'},
    )
