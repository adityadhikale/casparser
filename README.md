# CAS Advisory Platform

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python versions](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue)](https://github.com/adityadhikale/casparser)
[![Repository](https://img.shields.io/badge/GitHub-adityadhikale%2Fcasparser-black?logo=github)](https://github.com/adityadhikale/casparser)

**CASParser** is a comprehensive Python parser and portfolio analysis toolkit for Consolidated Account Statement (CAS) PDF files issued by **CDSL**, **NSDL**, **CAMS**, and **KFintech**.

It extracts demat equities, mutual fund folios, bonds, alternate investment funds (AIFs), NPS accounts, and transactions into structured **Excel (`.xlsx`)**, **CSV**, and **JSON** formats.

The web app also makes the CREST **Portfolio Excel** and **quarterly review deck** (PowerPoint) from the equities in a parsed CAS: upload the CAS once, add the cost per share of each stock, and download both.

---

## Key Features

- **Multi-Source CAS Support**:
  - **CDSL & NSDL**: Consolidated Demat accounts, equities, mutual fund holdings, corporate/government bonds, AIFs (NSDL "Alternate Investment Fund (A)" section), and NPS.
  - **CAMS & KFintech**: Detailed transactions and summary mutual fund folios.
- **Automated Excel (`.xlsx`) Export**:
  - **`CAS_Report_Combined` Sheet**: Full multi-section report (Investor Info, Category Summary, Mutual Funds, Transactions, Demat Holdings, Metadata).
  - **`Demat Holdings` Sheet**: Clean, formatted spreadsheet of all equity shares, bonds and AIFs (Category column: `equities`, `bonds`, `aif`).
  - **`Mutual Funds` Sheet**: Full portfolio breakdown with AMC names, folios, units, NAV, cost, and P&L.
  - **`Transactions` Sheet**: Chronological SIP and investment transactions with units, NAV, and stamp duty.
  - **`Investor & Summary` Sheet**: Investor KYC information and asset class totals (Demat, AIF, Insurance, Mutual Funds, NPS).
- **Standard Stacked CSV**: Matches the original multi-section web export format.
- **OpenXML Sanitization**: Automatic cleanup of non-printable control characters from PDF streams to guarantee error-free Excel generation.
- **Batch Processing**: Drop PDFs directly into `input/` and get generated reports in `output/`.
- **Flexible Security**: Automatically parses password-free PDFs and supports password-encrypted statements.
- **High Performance**: Built on `pypdfium2` for fast native PDF object extraction without external OCR or third-party engines.

---

## Supported Inputs

| Issuer | Variant(s) | Source |
|---|---|---|
| **CAMS** | Detailed, Summary | `mailback.camsonline.com` request |
| **KFintech** | Detailed, Summary | `mfs.kfintech.com` request |
| **NSDL** | Demat consolidated | NSDL CAS email (monthly) |
| **CDSL** | Demat consolidated | CDSL CAS email (monthly) |

---

## Directory Structure

```text
casparser/
├── input/                  # Place your CAS PDF statements here
├── output/                 # Generated Excel, CSV, and JSON reports
├── casparser/              # Core library parser modules
│   ├── parsers/            # CDSL, NSDL, CAMS, and KFintech parsers
│   ├── analysis/           # Capital gains and portfolio analytics
│   └── cli.py              # Command-line interface
├── api/                    # FastAPI backend (web application)
│   └── main.py             # API routes: /api/parse, /api/parse-multi, /api/market/*, /api/advisory/status
├── web/                    # Vite + React + TypeScript frontend
│   ├── src/                # React components, hooks, and styles
│   └── dist/               # Production build output (served by FastAPI)
├── data/                   # Equity Portfolio Advisory.xlsx (advisory model)
├── service.py              # PDF parse service (UI-agnostic, used by API)
├── consolidate.py          # Merges several members' statements into one family view
├── market.py               # Market data layer (Yahoo Finance stocks/indices; AMFI/mftool MF NAVs with Yahoo fallback)
├── excel_exporter.py       # Multi-tab Excel and formatted CSV builder
├── run_parser.py           # CLI batch / single-file runner
├── run_web.bat             # Windows one-click launcher for the web app
├── Dockerfile              # Multi-stage container build
├── requirements.txt        # Python dependencies
└── pyproject.toml          # Project configuration & dependencies
```

---

## Web Application (FastAPI + React)

A modern full-stack web dashboard that parses CAS statements in real-time, cross-references equity demat holdings against the internal CREST advisory model (`data/Equity Portfolio Advisory.xlsx`), and fetches live Yahoo Finance quotes and market indices.

### Features
- **Instant Client-Side Parsing**: Upload CAS PDFs (CDSL, NSDL, CAMS, KFintech) with optional password support. Nothing from the statement is permanently saved on the server.
- **Family Consolidation**: Upload up to 10 CAS PDFs at once (one per family member, each with its own password) to get one consolidated portfolio. Holdings with the same ISIN are merged into one line, and an Owner column plus a Family / member selector lets you switch between the combined view and each person. Combined Excel/CSV/JSON exports carry an Owner column. The app warns when statements cover different periods or share a PAN, and rejects identical files. A single PDF works exactly as before.
- **Equity Advisory Matching**: Instant BUY, ADD, HOLD, TRIM, SELL, and Not Covered badge matching by ISIN, ticker, and company name.
- **Live Market Feed**: Real-time indicative market strip (Nifty 50, Sensex, Bank Nifty, India VIX, USD/INR, Gold, Brent) with 1-month sparklines, today's P&L, day change %, and 52-week ranges via Yahoo Finance.
- **Mutual Fund NAVs**: Latest end-of-day NAV, NAV date, day change and current value for each fund, fetched primarily from AMFI via `mftool` (ISIN mapped to AMFI scheme code via `casparser-isin`) with Yahoo Finance as fallback. Shown in the Live market tab and as extra columns in the Mutual funds tab. Funds do not trade intraday, so these are daily NAVs, not live prices; each row shows its own NAV date.
- **Interactive Visualizations**: Asset allocation donut chart, advisory distribution bar chart, top holdings chart, and full export capabilities (formatted multi-tab Excel, CSV, JSON).
- **Portfolio review (Excel and deck)**: the **Make portfolio deck** button (top of the overview) opens the Portfolio review tab, which makes the CREST Portfolio Excel and review deck from the statement's equities. See [Portfolio review](#portfolio-review-excel-and-deck).

### Running Locally

#### Windows (One-Click)
Double-click `run_web.bat` in the root folder, or run:
```bat
run_web.bat
```
This starts the backend and automatically opens `http://127.0.0.1:8000`.

#### Manual Startup
```bash
# Activate virtual environment
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate

python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000` in your web browser.

The server reads `.env` and the code only when it starts. After pulling new code or editing `.env`, stop it (Ctrl+C) and start it again; a stale server answers new routes with "Method Not Allowed". While developing, add `--reload` to restart it on every code change.

#### Building the Frontend (Vite)
If you make frontend changes inside `web/`:
```bash
cd web
npm install
npm run build
```

---

## Docker Deployment

A production-ready multi-stage Dockerfile is included:

```bash
# Build the Docker image
docker build -t crest-casparser .

# Run the container on port 8000
docker run -p 8000:8000 crest-casparser
```
Access the application at `http://localhost:8000`.

### Azure Blob archive (optional)

Set both variables to keep a copy of every uploaded CAS PDF in Azure Blob Storage:

```bash
docker run -p 8000:8000   -e AZURE_STORAGE_CONNECTION_STRING="<connection string>"   -e AZURE_BLOB_CONTAINER="<container name>"   crest-casparser
```

- PDFs are stored as uploaded at `parsed/YYYY/MM/DD/HHMMSS_<id>/<file>.pdf`, or under `failed/...` when parsing fails. A family upload shares one folder.
- Passwords, advisory workbooks and generated reports are never stored.
- Uploads run in the background. If Azure is unreachable, parsing still works and the error is logged.
- Without the variables (e.g. on Render) nothing is uploaded. Never commit the connection string.

### Portfolio review (Excel and deck)

The CREST portfolio review generator lives in `review/` (its `crest` package, config and public templates) and is served under `/api/review/*`. It turns equity holdings from a CAS, with the cost per share entered for each, into the Portfolio Excel and the quarterly review deck (PowerPoint only for now). Only demat equities are used; mutual funds, bonds, AIFs and NPS are not part of the review yet.

**Why a cost per share is needed.** A CDSL or NSDL CAS gives each share's ISIN, name, quantity and market price on the statement date, but never what was paid for it. The Excel and deck need that cost for invested value, unrealised P&L and return. (The `cost` column in the parser's own Excel belongs to mutual funds: the total amount invested in a scheme, as printed in the CAS.)

**How to use it**

1. Upload the CAS and click **Parse statement**, then **Make portfolio deck**.
2. Check the client name and the as-on date (taken from the statement).
3. Click **Download template**: an `.xlsx` with the statement's stocks (ISIN, Symbol, Company Name, Quantity, and Owner in the family view) and an empty yellow **Cost per share (₹)** column.
4. Fill only that column, then **Upload cost file**. Costs fill the holdings that have none yet; an empty cell is skipped and the stock stays marked *Required*. Costs can also be typed straight into the table.
5. Untick any holding to leave out, then click **Portfolio Excel** or **Review deck (with Excel)**, and download the files when the run finishes.

A broker holdings export (`.xlsx`, `.xlsm` or `.csv`) works as the cost file too, if it has an ISIN or symbol column and a cost column headed e.g. *Average price*, *Avg. cost*, *Cost per share*, *Cost price*, *Buy price* or *Purchase price* (per share, not the total). For a broker file in the family view, choose whose file it is first; the template needs no choice because it has an Owner column.

| Variable | Purpose |
|---|---|
| `REVIEW_KEEP_MINUTES` | How long a finished run's files can be downloaded before they are deleted (default 60). |
| `CREST_HOSTED=1` | Hosted server: no LibreOffice expected, so no PDF. |
| `UNIVERSAL_SHEET_ID`, `UNIVERSAL_WORKSHEET`, `GOOGLE_CREDENTIALS_JSON` or `GOOGLE_CREDENTIALS_FILE` | The Universal Sheet (prices, views, results). Without them the local `review/templates/universal-sheet.xlsx` is used. |
| `CREST_DECK_TEMPLATE` | Path to the private deck template (`.pptx`, or `.b64` text). Default `review/templates/Deck_-_template.pptx`. |
| `NARRATIVE_PROVIDER`, `NARRATIVE_API_KEY`, `NARRATIVE_MODEL`, `TAVILY_API_KEY` | Optional AI research, ratings and narrative (see `review/.env.example`). |

- Nothing from a client's statement is kept: each run works in a temporary folder that is deleted when its files expire. Only per-stock AI caches and Universal Sheet snapshots (no client data) are kept under `review/runs/`.
- Runs are made one at a time, because a run can write AI-filled values back to the Universal Sheet.
- Costs are never assumed: a ticked holding without a cost per share is rejected with a message naming it.
- The deck template, the Universal Sheet, Google keys and `review/runs/` are gitignored. Never commit them.

**In production (Crest domain):** enter these in the hosting platform's settings; there is no `.env` there.

1. `CREST_HOSTED=1` (no LibreOffice: PowerPoint only), `UNIVERSAL_SHEET_ID`, and the `NARRATIVE_*` / `TAVILY_API_KEY` keys.
2. `GOOGLE_CREDENTIALS_JSON`: the whole contents of the Google service-account key file, so no key file is needed. The service account needs edit access to the Universal Sheet, because runs write AI-filled values back to it.
3. The deck template is a private file and is never in git or in the image (`.dockerignore`). Make it available as a secret file the platform mounts, and set `CREST_DECK_TEMPLATE` to its path. It may be a `.b64` text copy:

   ```powershell
   [Convert]::ToBase64String([IO.File]::ReadAllBytes("review\templates\Deck_-_template.pptx")) | Set-Clipboard
   ```

4. Run one instance and one process (no `--workers`, no scale-out): runs are queued in memory, one at a time, and a run's files live on that instance until they expire.
5. A restart empties `review/runs/` (AI caches and Universal Sheet snapshots, no client data); the next runs rebuild it.

Locally, a relative `GOOGLE_CREDENTIALS_FILE` (e.g. `secrets/google-service-account.json`) is read from inside `review/`; an absolute path (e.g. the key in the generator's own `secrets/` folder) is used as it is.

---

## Quickstart

### 1. Installation

Clone the repository and install requirements:

```bash
git clone https://github.com/adityadhikale/casparser.git
cd casparser
python -m venv .venv
# On Windows:
.\.venv\Scripts\activate
# On Linux/macOS:
source .venv/bin/activate

pip install -e .
```

### 2. Running the Parser (Automated)

1. Drop your CAS PDF into the `input/` folder.
2. Run the automated runner:

```bash
# If your PDF does not have a password:
python run_parser.py

# If your PDF is password-protected:
python run_parser.py -p "YOUR_PASSWORD"
```

All parsed files will be created in `output/`:
- `<filename>.xlsx` (Formatted multi-tab Excel workbook)
- `<filename>_formatted.csv` (Multi-section CSV report)
- `<filename>_parsed.json` (Full raw JSON data)

---

## Usage

```python
import casparser

# Parse statement to typed Pydantic models (CASData or NSDLCASData)
data = casparser.read_cas_pdf("input/statement.pdf", password="")

# Get data in JSON format
json_str = casparser.read_cas_pdf("input/statement.pdf", password="", output="json")

# Get transactions data in CSV format
csv_str = casparser.read_cas_pdf("input/statement.pdf", password="", output="csv")
```

---

## Data Structure

`read_cas_pdf` returns a typed Pydantic model — `CASData` for CAMS / KFintech statements, and `NSDLCASData` for NSDL / CDSL demat statements (see `casparser.types`). With `output="json"` the same shape is serialised to a JSON string.

Machine-readable JSON Schema files are generated under `schema/`.

### CAMS / KFintech — `CASData`

```ts
// decimal = a JSON string holding an exact decimal number, e.g. "4999.75"
{
  statement_period: { from: string, to: string },   // "01-Apr-2024"
  file_type: "CAMS" | "KFINTECH",
  cas_type: "DETAILED" | "SUMMARY",
  investor_info: { name: string, email: string, address: string, mobile: string },
  folios: {
    folio: string,                       // "12345678 / 90"
    amc: string,
    name: string | null,                 // folio holder's name as printed;
                                         // null on older templates that omit it
    PAN: string | null,
    KYC: "OK" | "NOT OK" | null,
    PANKYC: "OK" | "NOT OK" | null,
    schemes: {
      scheme: string,
      advisor: string | null,            // distributor ARN / RIA code
      rta_code: string,                  // scheme's per-RTA code
      rta: string,                       // registrar: "CAMS", "KFINTECH", …
      type: string | null,               // "EQUITY" | "DEBT" | …
      isin: string | null,
      amfi: string | null,
      nominees: string[],
      open: decimal,                     // opening unit balance
      close: decimal,                    // closing unit balance (as printed)
      close_calculated: decimal,         // open + sum of parsed units
      valuation: { date: string, nav: decimal, cost: decimal | null, value: decimal },
      transactions: {
        date: string,                    // ISO: "2024-04-01"
        description: string,
        amount: decimal | null,
        units: decimal | null,           // null for non-unit rows (taxes)
        nav: decimal | null,
        balance: decimal | null,         // running unit balance
        type: string,                    // see transaction types below
        dividend_rate: decimal | null,   // DIVIDEND_* rows only
        gift_folio: string | null,       // GIFT_IN/OUT only: counterparty folio
      }[],
    }[],
  }[],
  parse_warnings: string[],
}
```

### Transaction types

| `type` | Meaning |
|---|---|
| `PURCHASE` / `PURCHASE_SIP` | Lump-sum / SIP-instalment purchase |
| `REDEMPTION` | Redemption / withdrawal |
| `SWITCH_IN` / `SWITCH_IN_MERGER` | Units received from a switch (or scheme merger) |
| `SWITCH_OUT` / `SWITCH_OUT_MERGER` | Units moved out via a switch (or scheme merger) |
| `DIVIDEND_PAYOUT` / `DIVIDEND_REINVEST` | IDCW / dividend rows — these carry `dividend_rate` |
| `STT_TAX` / `STAMP_DUTY_TAX` / `TDS_TAX` | Tax rows — `amount` only, no units |
| `SEGREGATION` | Units allotted in a segregated (side-pocketed) portfolio |
| `GIFT_IN` / `GIFT_OUT` | Units gifted in / out via inter-folio transfer |
| `REVERSAL` | Reversed / rejected transaction |
| `MISC` / `UNKNOWN` | Anything that doesn't match the above |

### NSDL / CDSL — `NSDLCASData`

Demat statements return holdings grouped per demat account:

```ts
{
  statement_period: { from: string, to: string },
  file_type: "NSDL" | "CDSL",
  investor_info: { name: string, email: string, address: string, mobile: string },
  accounts: {
    name: string,                        // account / DP name
    type: string,                        // "NSDL" | "CDSL"
    dp_id: string | null,
    client_id: string | null,
    folios: number,                      // count of MF folios in the account
    balance: decimal,                    // total account valuation
    owners: { name: string, PAN: string }[],
    equities: {
      isin: string, name: string | null,
      num_shares: decimal, price: decimal, value: decimal,
      symbol: string | null, exchange: string | null,   // from the ISIN DB
    }[],
    mutual_funds: {
      isin: string, name: string | null,
      amfi: string | null, type: string | null,         // from the ISIN DB
      balance: decimal, nav: decimal, value: decimal,
      avg_cost: decimal | null, total_cost: decimal | null,
      ucc: string | null, folio: string | null,
      pnl: decimal | null, return: decimal | null,
    }[],
    bonds: {
      isin: string, name: string | null,
      num_bonds: decimal, value: decimal,
      face_value: decimal | null, coupon_rate: decimal | null,
      coupon_frequency: string | null, maturity_date: string | null,
      market_price: decimal | null,
    }[],
    aifs: {                              // Alternate Investment Funds (NSDL "(A)" section)
      isin: string, name: string | null,
      balance: decimal, nav: decimal, value: decimal,
    }[],
  }[],
  parse_warnings: string[],              // non-fatal demat data-quality warnings
  nps: {                                 // National Pension System, if present (CDSL)
    pran: string | null,                 // PRAN (as printed; often masked)
    nps_sp: string | null,               // NPS service provider / CRA, e.g. "PROT"
    value: decimal,                      // reported NPS portfolio value
    schemes: {
      scheme: string, fund_manager: string | null,
      tier: string | null,               // "I" | "II"
      asset_class: string | null,        // "E" | "C" | "G" | "A"
      units: decimal, nav: decimal, value: decimal,
    }[],
  } | null,
}
```

---

## CLI Usage

The built-in command line interface provides quick terminal summaries and capital gains reports:

```bash
# Display summary in console:
casparser path/to/statement.pdf -p "" -s

# Generate Capital Gains report:
casparser path/to/statement.pdf -p "PASSWORD" -g

# Export Schedule 112A for ITR filing:
casparser path/to/statement.pdf -p "PASSWORD" --gains-112a ask -o output.csv
```

---

## Generated Excel Structure

| Sheet Name | Content |
|---|---|
| **`CAS_Report_Combined`** | Complete consolidated statement with formatted tables for Investor KYC, Portfolio Summary, Mutual Funds, Transactions, and Demat Holdings. |
| **`Demat Holdings`** | DP ID, Client ID, BO ID, Company Name, ISIN, Category (`equities`, `bonds`, `aif`), Shares, and Closing Value. No cost: a CAS does not print a purchase cost for shares. |
| **`Mutual Funds`** | Folio Number, AMC Name, Scheme Name, ISIN, Type (fund category from the ISIN database: `EQUITY` = equity fund, `DEBT` = debt fund, blank when unknown), Units, NAV, Valuation, Cost (total invested), and Absolute/Percentage Gains. |
| **`Transactions`** | Date, Folio, Scheme, Type (SIP/Purchase), Units, Price, Stamp Duty, and Running Balance. |
| **`Investor & Summary`** | Name, PAN, Address, Pincode, Statement Dates, and Asset Breakdown (Demat, AIF, Insurance, Mutual Funds, NPS). AIF value is shown on its own line, not inside Demat. |

---

## License

This project is licensed under the [MIT License](LICENSE).
