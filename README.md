# MoneyTrail

MoneyTrail is a local-first UPI and bank-statement categorizer. Run it on your
own computer to review transactions, understand spending by category and
period, and export reports. The project repository is on GitHub, but the
interactive app itself is a Python web server: GitHub Pages cannot run its
parser, API, or categorization model.

## What it does

- Reads CSV, XLS, XLSX, and text-based PDF statements (including password-
  protected PDFs when you provide the password).
- Finds statement columns, parses transactions, reports skipped rows, and
  checks printed totals and balances where the statement provides them.
- Categorizes transactions using clear transaction rules, merchant matches,
  and a locally downloaded SetFit model. Review and edit suggested labels.
- Shows period-based spending, category shares, charts, cash flow, trends,
  top merchants, largest expenses, and rising-category alerts.
- Exports the reviewed transactions and analysis as CSV, XLS, XLSX, or PDF.

The app's categories are Food & Dining, Groceries, Shopping, Transport &
Travel, Bills & Utilities, Rent & EMI, Health, Education, Entertainment,
Personal Care, Investments, Insurance, Cash Withdrawal, Miscellaneous, Income,
and Self Transfer. Income and Self Transfer are not counted as spending.

## Requirements

- Python 3.11 (64-bit recommended)
- Git
- Internet access for the initial Python package installation and model
  download
- Disk space for Python packages and the model. The ML dependencies are large;
  allow several gigabytes during installation.

The instructions below assume Windows PowerShell first. macOS/Linux commands
are included afterward.

## Install and run on Windows

### 1. Install Python and Git

Install Python 3.11 and Git if they are not already installed. Open a new
PowerShell window and confirm Python is available:

```powershell
py -3.11 --version
git --version
```

### 2. Clone the repository and create a virtual environment

```powershell
git clone https://github.com/imtanmoyd/moneytrail.git
cd moneytrail
py -3.11 -m venv .venv
```

You do not have to activate the virtual environment; the commands below call
its Python executable directly. This also avoids PowerShell script execution
policy issues.

### 3. Install dependencies

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

This installs the pinned project environment, including the ML inference
packages. It can take time and use significant disk space.

### 4. Download the categorization model

Model weights are intentionally not stored in Git. Download them once into
the expected local folder:

```powershell
.\.venv\Scripts\python.exe -c "from setfit import SetFitModel; SetFitModel.from_pretrained('Sumeetgpt/indian-transaction-categorizer').save_pretrained('models/indian-transaction-categorizer')"
```

This requires an internet connection and saves the model on this computer.
Afterward, MoneyTrail loads it from disk and does not download or retrain it
when the website starts. Review the model card and its license on Hugging Face
before redistributing model files.

### 5. Start MoneyTrail

From the repository root:

```powershell
.\.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:8000** in your browser. Keep the terminal window open
while using the app; press `Ctrl+C` there to stop the server.

### Optional: activate the environment

If you prefer activating the environment, use:

```powershell
.\.venv\Scripts\Activate.ps1
python app.py
```

If PowerShell blocks activation, use the direct `.venv\Scripts\python.exe`
commands above instead.

## macOS and Linux

Install Python 3.11 and Git, then run these commands from a terminal:

```bash
git clone https://github.com/imtanmoyd/moneytrail.git
cd moneytrail
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -c "from setfit import SetFitModel; SetFitModel.from_pretrained('Sumeetgpt/indian-transaction-categorizer').save_pretrained('models/indian-transaction-categorizer')"
python app.py
```

Open **http://127.0.0.1:8000**. Stop the server with `Ctrl+C`.

## Using the app

1. Choose a CSV, XLS, XLSX, or text-based PDF statement (maximum 20 MB).
2. Enter the PDF password if the PDF is protected.
3. Scan the statement and review the parsed transactions and suggested labels.
4. Search, filter, sort, or edit a category. A correction applies to matching
   payees in the current upload only; it does not retrain the model.
5. Select a period in MasterAnalysis to review spending and comparisons.
6. Download the reviewed result or report in CSV, XLS, XLSX, or PDF format.
7. Use **Clear & start again** to remove the current in-memory review session.

Image-only/scanned PDFs are not supported; the PDF must contain extractable
text and tables. If a statement's layout is unusual, check the skipped-row
details and compare the displayed statement checks with the original statement.

## Privacy and local operation

- The app binds to `127.0.0.1` by default, so it is available only on the
  computer running it.
- Uploaded statements and corrections are kept in process memory, not saved
  to a database or temporary upload files. Sessions expire after 30 minutes
  of inactivity and are cleared when the server stops.
- The app limits uploads to 20 MB, disables HTTP access logging, and does not
  use analytics or tracking cookies. Streamlit usage statistics are disabled
  in `.streamlit/config.toml`.
- The initial model download contacts Hugging Face. Subsequent scans use the
  local model. Do not expose the server to a public network without adding
  suitable authentication and reviewing the privacy implications.
- Do not commit bank statements, labelled personal data, model weights, or
  generated reports. `.gitignore` excludes these local files.

## Command-line tools

Run commands from the repository root using the virtual environment's Python.

### Categorize a statement

```powershell
.\.venv\Scripts\python.exe -m moneytrail.predict --file "C:\path\to\statement.pdf"
```

The command accepts CSV, XLS, XLSX, and text-based PDF. By default it loads the
SetFit model from `models/indian-transaction-categorizer` and writes generated
files under the ignored `results/` directory. See all options with:

```powershell
.\.venv\Scripts\python.exe -m moneytrail.predict --help
```

To parse and export transactions without a model:

```powershell
.\.venv\Scripts\python.exe -m moneytrail.predict --file "C:\path\to\statement.csv" --parse-only
```

### Train a separate classifier (optional)

Training is not required to run the web app. Training data is not included in
the repository. Prepare a CSV with non-empty `text` and `category` columns;
optionally prepare a separate labelled CSV for held-out evaluation:

```powershell
.\.venv\Scripts\python.exe -m moneytrail.train --data data\train.csv --real data\real_test.csv
```

The training program compares word/character TF-IDF classifiers using
merchant-grouped cross-validation and macro-F1. It saves the selected
scikit-learn pipeline as `models/moneytrail.joblib` and evaluation artifacts
under `results/training/`. The web app loads the SetFit model directory above;
it does not automatically switch to this separately trained joblib pipeline.
See all training options with:

```powershell
.\.venv\Scripts\python.exe -m moneytrail.train --help
```

## Tests

Run the test suite from the repository root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## Troubleshooting

**“Model not found” or a model-loading error**

- Confirm the model download completed and this folder exists:
  `models/indian-transaction-categorizer/`
- Run the download command again from the repository root if needed.

**`ModuleNotFoundError`**

- Install dependencies using the virtual environment's Python:
  `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`
- Make sure you are running commands from the cloned `moneytrail` directory.

**Port 8000 is already in use**

Stop the other local server, or launch on another port:

```powershell
.\.venv\Scripts\python.exe -m uvicorn moneytrail.web:app --host 127.0.0.1 --port 8001 --access-log false
```

Then open **http://127.0.0.1:8001**.

**A PDF is rejected or has no readable rows**

- Confirm it is a text-based PDF rather than a scan/image-only PDF.
- Enter the correct password if encrypted.
- Check that the statement includes transaction dates, descriptions, and
  debit/credit amounts in a layout the parser can recognize.

## Repository layout

```text
app.py                  Local web-server entry point
moneytrail/             Parser, categorizer, analysis, reports, and CLI tools
static/                 Web interface, styles, logo, and local chart library
tests/                  Parser, categorization, analysis, and training tests
.streamlit/config.toml  Disables Streamlit usage statistics
requirements.txt        Pinned Python dependencies
models/                 Local models; weights are not committed
data/                   Local training/evaluation data; not committed
results/                Generated outputs; not committed
ailogs/                 Project change and maintenance logs
```
