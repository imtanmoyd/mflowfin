# mflowfin

**A clearer picture of your money.** mflowfin turns UPI and bank statements
into categorized transactions, spending summaries, and downloadable reports.

<p align="center">
  <a href="https://mflowfin.vercel.app/"><strong>Open the live app</strong></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/imtanmoyd/mflowfin">View the source on GitHub</a>
</p>

Screenshots below are fixed **1440x900 desktop captures** made with the
included **synthetic demo statement**. All names, dates, balances, and
transactions in the demo are fictional.

## Screenshots

### Start (local mode)

![mflowfin start page](docs/screenshots/01-home.png)

### Review and categorize transactions

![Transaction review with editable categories and statement checks](docs/screenshots/02-review.png)

### Understand spending

![MasterAnalysis summary showing spending, income, net flow, and investments](docs/screenshots/03-analysis.png)

![Spending mix, category comparison, trends, and cash flow charts](docs/screenshots/04-charts.png)

## Try the demo

1. Open the [live app](https://mflowfin.vercel.app/).
2. Download [the synthetic demo statement](docs/demo-statement.csv).
3. Upload it and select **Scan statement**.
4. Review the suggested categories, then explore **MasterAnalysis** and the
   CSV, XLS, Excel, and PDF export buttons.

The sample covers three months and includes everyday purchases, income,
investments, and an own-account transfer. It is safe to use for a walkthrough;
do not upload a real statement if you do not want it sent to the hosted service.

## What it does

- Reads CSV, XLS, XLSX, and text-based PDF statements, including password-
  protected PDFs when you provide the password.
- Detects common bank-statement columns, parses transactions, reports skipped
  rows, and checks totals or running balances when the statement provides them.
- Suggests categories using transaction rules and merchant matching. Review
  and edit labels; corrections apply only to matching payees in the current
  upload and are not retained or used to retrain a model.
- Filters, searches, sorts, and reviews transactions.
- Summarizes spending by day, week, month, year, or custom date range, with
  charts for categories, trends, and cash flow.
- Flags categories that rise by more than 20% and Rs 500 over the average of
  the previous three comparable periods, when enough history is available.
- Includes eligible investment debits in spending; income and own-account
  transfers are not counted as spending.
- Exports reviewed transactions and analysis as CSV, XLS, XLSX, or PDF.

Categories include Food & Dining, Groceries, Shopping, Transport & Travel,
Bills & Utilities, Rent & EMI, Health, Education, Entertainment, Personal Care,
Investments, Insurance, Cash Withdrawal, Miscellaneous, Income, and Self
Transfer. Unknown debits default to Miscellaneous so they can be reviewed.

## Run locally

Python 3.11 and Git are required. Local mode binds to `127.0.0.1`.

### Windows PowerShell

```powershell
git clone https://github.com/imtanmoyd/mflowfin.git
cd mflowfin
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:8000**. Leave the terminal running while you use the
app; press `Ctrl+C` to stop it. The commands use the virtual environment
directly, so activation is optional.

To install test dependencies too:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### macOS and Linux

```bash
git clone https://github.com/imtanmoyd/mflowfin.git
cd mflowfin
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:8000**. Stop the server with `Ctrl+C`.

## Command line

Run these commands from the repository root.

Categorize a statement and write the generated files under the ignored
`results/` directory:

```powershell
.\.venv\Scripts\python.exe -m mflowfin.predict --file "C:\path\to\statement.pdf"
```

See all options, or parse a file without assigning categories:

```powershell
.\.venv\Scripts\python.exe -m mflowfin.predict --help
.\.venv\Scripts\python.exe -m mflowfin.predict --file "C:\path\to\statement.csv" --parse-only
```

## Privacy and file handling

- **Local mode:** statement processing runs on your computer. Uploads and
  corrections are held in process memory, not written to an application
  database or temporary upload file. Sessions expire after 30 minutes of
  inactivity or when the server stops.
- **Hosted app:** a statement is transmitted to the Vercel-hosted backend for
  processing. The application does not persist uploaded statements to a
  database or temporary upload file. Use local mode if the statement must stay
  on your own computer.
- Uploads are limited to 20 MB. Image-only or scanned PDFs are not supported;
  the PDF needs extractable text.
- Do not commit bank statements, personal labelled data, or generated reports.
  The repository's `.gitignore` excludes local data and outputs.

## Tests

Install test tools and run the suite:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

## Repository layout

```text
app.py                  Local web-server entry point
mflowfin/               Statement parser, categorizer, analysis, reports, and CLI
static/                 Web interface, styles, logo, and local chart library
tests/                  Parser, categorization, and analysis tests
docs/demo-statement.csv Fictional statement for safely trying the app
docs/screenshots/       README screenshots captured with synthetic demo data
requirements.txt        Application dependencies
requirements-dev.txt    Test dependencies
results/                Generated outputs (ignored by Git)
ailogs/                 Project change and maintenance logs
```
