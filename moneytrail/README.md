# MoneyTrail

MoneyTrail is a local-first bank statement categorizer and spending dashboard.
It turns a CSV, XLS, XLSX, or text-based PDF into an editable transaction
review, a period-based MasterAnalysis, and downloadable reports.

## Start the website

Use Python 3.11 and the project virtual environment:

```powershell
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:8000`. The server binds to loopback only. It does not
write uploaded statements, corrections, reports, or chart images to disk.
Uploads are limited to 20 MB and held in process memory. The **Clear & start
again** button deletes the in-memory session; closing the page also asks the
server to clear it. Stopping the server clears all remaining sessions.

The page offers:

- CSV, XLS, XLSX, and text-PDF parsing, with an optional password for protected
  PDFs.
- Date-ordered transaction review, search, category filtering, sorting, and
  editable labels. A correction updates matching payees throughout the session.
- Day, week, month, year, and custom-date MasterAnalysis views with spending,
  receipts, net flow, category charts, cash-flow charts, trends, merchants,
  largest expenses, and rising-category alerts.
- CSV, XLS, XLSX, and charted PDF downloads. The XLSX contains summary,
  credit/debit, and transaction sheets.

The interface uses a locally vendored ECharts bundle. It makes no external
script, font, analytics, or tracking requests. The server disables request
access logging and sends no-store headers. The page uses semantic headings and
metadata, while explicitly asking search engines not to index a private
financial workspace.

## Local model

The local SetFit model is loaded from
`models/indian-transaction-categorizer/` on the first scan and is never
downloaded or retrained by the website. To install it once while online:

```powershell
.\.venv\Scripts\python.exe -c "from setfit import SetFitModel; SetFitModel.from_pretrained('Sumeetgpt/indian-transaction-categorizer').save_pretrained('models/indian-transaction-categorizer')"
```

After that download, scan requests load only from that local directory. Model
weights, the virtual environment, datasets, labelled examples, and generated
results are ignored by Git. Keep `assets/` empty; the web app does not use it.

## Categories and confidence

Transactions use these labels: Food & Dining, Groceries, Shopping, Transport &
Travel, Bills & Utilities, Rent & EMI, Health, Education, Entertainment,
Personal Care, Investments, Insurance, Cash Withdrawal, Miscellaneous, Income,
and Self Transfer. Income and Self Transfer are not treated as spending.

The synthetic dataset's 21 source labels map to those 16 targets as follows:

| Source labels | MoneyTrail label |
| --- | --- |
| ATM & Cash | Cash Withdrawal |
| Eating Out | Food & Dining |
| Groceries | Groceries |
| Shopping & Clothing | Shopping |
| Transportation & Gas; Travel | Transport & Travel |
| Utilities; Fees & Interest | Bills & Utilities |
| Rent & Mortgage; Loan Payment | Rent & EMI |
| Hospital & Medical; Medicine & Pharmacy | Health |
| Education | Education |
| Entertainment & Subscriptions | Entertainment |
| Personal Care | Personal Care |
| Investments & Savings Transfer | Investments |
| Insurance | Insurance |
| Kids Activities | Miscellaneous |
| Income & Deposits; Salary | Income |
| Internal Transfer | Self Transfer |

The categorization order is a session correction, clear transaction rules,
high-precision merchant match, local model, then Needs review when confidence
is low or a person-to-person payment has no stated purpose. Review suggestions
are not claimed to be independently accurate. No real development or test
labels were present when this app was assembled, so real-statement accuracy
and a best-model selection on those sets are not reported.

## Terminal model workflow

Training data and results are kept outside `assets/`:

```powershell
.\.venv\Scripts\python.exe -m moneytrail.train --data data\train.csv --real data\real_test.csv
.\.venv\Scripts\python.exe -m moneytrail.predict --file path\to\statement.csv
```

Grouped cross-validation compares word/character TF-IDF with Logistic
Regression, calibrated Linear SVM, and Complement Naive Bayes. Supply only a
separate labelled CSV to `--real` for a held-out evaluation; do not use an
unlabelled statement as test data. Terminal outputs go to the ignored
`results/` directory. The website does not call the training workflow.

## Development

Install the pinned environment with:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Run tests with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

The project `.gitignore` excludes virtual environments, private statement data,
local model weights, and generated results. Keep the local model available for
the website, but do not commit it or private bank statements.
