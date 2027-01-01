# mflowfin change log

## 2026-12-31

- Started Stage 1: added narration normalization, merchant-key grouping, and a
  grouped cross-validation trainer comparing Logistic Regression, calibrated
  Linear SVM, and Complement Naive Bayes.
- At the initial setup, labeled training and held-out test data were absent,
  so no model or evaluation metrics had been generated.
- Found the uploaded annual statement in CSV, PDF, and XLS formats. It is not
  labelled training data, so it cannot replace `data/train.csv` or
  `data/my_labelled.csv`. The requested Stage 2 inputs and Stage 3 download
  formats are PDF, CSV, and XLS; those stages remain gated on the earlier
  workflow.
- Made `--real` mandatory so the final report cannot silently substitute
  training data for the requested held-out labelled test set.
- Created the Python 3.11 `.venv`, installed the requested core and planned
  Stage 2/3 packages, and recorded the tested environment in `requirements.txt`.
- Added focused unit tests for normalization, category mapping, group isolation,
  search parameter compatibility, and input validation. All five tests passed;
  a temporary end-to-end smoke test also passed without using bank data.
- The trainer's default data path was moved to `assets/datasets/training/`.

## Stage 2 implementation and validation

- Added in-memory CSV, XLS, XLSX, and text-PDF parsing with bank-column mapping,
  skipped-row counts, debit/credit handling, running-balance reconciliation,
  and PDF password prompting.
- Added model-only prediction, debit-only spending, own-account transfer
  exclusion, same-day-of-month spending alerts, and comparisons between
  neighboring files that appear to represent the same statement.
- Added CSV, legacy XLS, and PDF exports under dataset-specific result folders.
  Outputs use distinct names, leave uploads in place, and refuse to overwrite
  existing results unless `--overwrite` is specified.
- Tested the uploaded CSV, XLS, and PDF copies locally without printing or
  storing transaction content. Each parsed without skipped rows; normalized
  date/debit/credit/balance rows matched across formats. PDF statement totals
  and balance arithmetic, and spreadsheet running balances, reconciled.
  Extracted PDF narration text is not identical to the spreadsheet narration.
- Added Stage 2 regression coverage. All 12 unit tests pass and Pylance reports
  no workspace diagnostics or syntax errors in the updated Python modules.
- At that stage, prediction was blocked because no trained model existed. No
  categories or categorized exports were fabricated.
- Refreshed `requirements.txt` from the project's tested virtual environment.
- The categorized-export CLI had stopped before parsing because
  `models/moneytrail.joblib` is required for predictions. Since the labelled
  training files are still absent, moved the three matching statement copies
  into `datasets/dataset_20260101_20261230_7bae02c2e4fe` and produced clearly
  named, explicitly unclassified CSV, XLS, and PDF exports in its
  `results_unclassified` subfolder. Each has 665 parsed rows and no skipped
  rows; normalized transaction signatures match across all three inputs.
  PDF totals and balance checks match. PDF/spreadsheet narration text matches
  exactly for 81.1% of rows, so narration differences are disclosed.
- Added a report mode for unclassified exports so file names and the PDF
  clearly disclose that categories and category alerts were not generated.
  All 13 regression tests pass.
- Organized the statement source copies under
  `assets/datasets/dataset_20260101_20261230_7bae02c2e4fe/` and set prediction
  output defaults to `assets/outputs/`.
- Added `predict.py --parse-only` so parsing, duplicate-format checks, and
  exports work without a trained model. It creates CSV/XLS/PDF outputs plus a
  simple five-column CSV sorted oldest-to-newest by date, preserving source
  order for same-day transactions. The actual statement produced 665 rows
  with no skipped transactions; no categories were invented.
- The model design remains the grouped merchant-aware comparison already in
  `train.py`: word/character TF-IDF with Logistic Regression, calibrated
  Linear SVM, and Complement Naive Bayes, selected on grouped-CV macro-F1.
  Training is blocked until labeled files are provided in
  `assets/datasets/training/`.

## Model reset and categorization

- Replaced the old root-level script layout with the `moneytrail/` package;
  kept statement parsing, reporting, tests, and training responsibilities
  separate. Removed the first trained baseline after its predictions showed
  poor transfer to the provided statement.
- Added the MIT-licensed, 970-row synthetic dataset from
  `Karthik-Eswar/indian-transaction-categorization-synthetic` at upstream
  revision `6f0cc4b8590d33f64068b2bb2d0397396db087a5`. Its 21 fine labels map
  into the five requested MoneyTrail categories.
- Compared three word/character TF-IDF baselines with five-fold
  merchant-grouped macro-F1. Scores: calibrated Linear SVM 0.9334,
  Complement Naive Bayes 0.9236, Logistic Regression 0.9143. These scores are
  cross-validation results on synthetic data, not real-statement accuracy.
- Adopted the companion SetFit model by `Sumeetgpt`, pinned to revision
  `80d4313d3036b7c97718c9874afe3c61c1c3bcef`, as the local inference model
  because it predicts the dataset's fine-grained Indian narration labels.
  Publisher-reported evaluation numbers are identified as external, not
  MoneyTrail results.
- Added a 0.60 confidence review flag and excluded high-confidence
  `Internal Transfer` predictions from eligible spending. The fine model
  label and review flag remain visible in exports; real-statement accuracy
  remains unverified without user-labeled examples.
- Generated categorized CSV/XLS/PDF results and a date-sorted simple CSV
  from the statement. The parser reconciles the statement formats; the
  statement was not used as training or final-test data.
- No separate `my_labelled.csv` was provided, so no final-test metrics are
  available.
- Final folder cleanup: `assets/` now contains only `datasets/` and
  `outputs/`; the SetFit model lives in the root `models/` folder, and the
  comparison CSV lives in `assets/outputs/training/`. Renamed `ailog/` to
  `ailogs/`.
- Updated the broad category labels to preserve meaningful domains such as
  Groceries, Food & Dining, Travel & Transportation, Investments & Savings,
  Income & Deposits, and Miscellaneous. Regenerated the categorized exports
  with all transaction rows in chronological date order.
- Re-ran merchant-grouped synthetic cross-validation for the 18-category
  taxonomy: calibrated Linear SVM 0.9449 macro-F1, Complement Naive Bayes
  0.9310, and Logistic Regression 0.9286. These are synthetic CV scores, not
  estimates of accuracy on real bank statements.
- Added the interactive `MasterAnalysis` dashboard with day, week, month, year,
  and custom calendar ranges; colorful category charts; a credit/debit chart
  that breaks out investment contributions; and a charted Excel download.
- Created the full-statement `MasterAnalysis_20260101_20261230.xlsx` workbook
  beside the categorized exports, with summary charts and 665 chronological
  transaction details.

## Stage 3 local-first web app

- Replaced the Streamlit-only entry point with a loopback-bound FastAPI app and
  a responsive HTML/CSS/JavaScript interface: upload, scan, review, analysis,
  downloads, and clear.
- Added the 21-source-label to 16-target-label mapping and made rule, merchant,
  local-model, confidence-review, and session-correction precedence explicit.
  P2P narrations without a stated purpose and low-confidence predictions remain
  in Needs review; suspected own transfers are not counted as spending.
- Extended statement parsing to preserve transaction times, use one detected
  date format per file, report unreadable source rows, and use balance math to
  establish same-day chronology when timestamps are unavailable.
- Added Day, Week, Month, Year, and Custom MasterAnalysis ranges; summary
  metrics; category, trend, and credit/debit/investment charts; merchant and
  expense lists; and rising-category checks against three comparable periods.
- Added in-memory CSV, XLS, XLSX, and charted PDF exports. The web app uses no
  upload temp files, database, browser storage, analytics, or user-data logs.
  Uvicorn access logs are disabled, pages use no-store headers, and the local
  ECharts 5.6 bundle is retained with its Apache license.
- Added `.gitignore` rules for virtual environments, assets/data/results,
  private labeled examples, model weights, bytecode, and local secrets. At the
  user's request, cleared the statement copies, training CSV, and generated
  exports from `assets/`, leaving only its empty-directory placeholder. The
  app does not write uploads or reports there.
- Removed existing environment, model, dataset, and cache paths from the Git
  index without deleting the local virtual environment or model. The rejected
  push still needs a history cleanup because the existing `Draft 1.0` commit
  already contains GitHub-blocked large blobs; no commit history was rewritten.
- Validation: 30 unit tests pass; changed Python files compile; Pylance reports
  no workspace diagnostics. Local HTTP and browser smoke tests passed for
  upload, categorization review, same-payee correction, hourly analysis,
  CSV/XLS/XLSX/PDF downloads, clear, and mobile layout without horizontal page
  overflow.
- No `real_dev.csv` or `real_test.csv` was available. Real-statement accuracy
  and the requested real-data best-model selection remain unverified; no
  accuracy result is claimed.

## 2026-12-31 interaction and progress polish

- Made the hero cashflow illustration fit its container at mobile widths and
  added a restrained hover response to its core, orbit lines, and nodes.
- Turned the journey labels into an accessible progress tracker with animated
  milestone fill and an active-step spinner during scanning, categorization
  corrections, analysis updates, and exports.
- Increased the readability of journey labels, upload guidance, and scan
  status text.
- Verified the hover transform in-browser, checked layout containment and no
  horizontal overflow at 320px, 375px, 720px, and desktop widths, and scanned
  the provided statement through the updated flow before clearing the test
  session. The stage tracker reported Upload busy during scanning and
  Understand complete when MasterAnalysis rendered.
- Removed the 320px minimum body width that forced horizontal scrolling when a
  narrow viewport's scrollbar reduced its usable layout width.
- All 30 `unittest` cases pass and `node --check static/app.js` succeeds.

## 2026-12-31 design refresh and local service recovery

- Reworked the upload page into a dark indigo hero with a soft lavender
  workspace, stronger upload/review/analysis hierarchy, and a compact
  statement-processing panel. Removed the former green-heavy palette and
  recolored category and chart series consistently.
- Kept the light/dark themes, local-only assets, responsive layout, and reduced
  motion support. Verified the 375px mobile viewport has no horizontal page
  overflow.
- Confirmed the reported document-fetch failure came from the local app not
  listening (`ERR_CONNECTION_REFUSED`), not a model response. Added a scan
  message that explains how to restart the local service if it cannot be
  reached.
- Restarted the app on `127.0.0.1:8000`; the home page, CSS, and JavaScript
  return HTTP 200. A two-row synthetic CSV scan reached the local model and
  the in-memory review session was cleared afterward.
- All 30 `unittest` cases pass. No real-statement contents or accuracy results
  were used for this verification.

## 2026-12-31 category breakdown and investment handling

- Replaced the merchant, largest-expense, and rising-category insight cards
  with a selected-period category spending breakdown and animated share bars.
- Updated the chart palette so categories have clearly distinguishable,
  consistent colors across the donut, bar, and cash-flow charts.
- Added a targeted Zerodha merchant rule that takes precedence over a generic
  transfer prediction, with regression coverage for investment and transfer
  handling. Did not broaden matching to generic bank names.
- Removed the now-unused insight calculations from the analysis response.
- Re-ran the supplied statement locally through the refreshed app, verified
  the full-statement custom period and category-share bars, and visually
  checked the chart palette. No transaction contents or personal spending
  totals were added to this log.
- All 30 unit tests pass and `node --check static/app.js` succeeds. No
  real-labeled development/test data is available, so general model accuracy
  remains unverified; the upload was not used for training.

## 2026-12-31 narration categorization refinements

- Added direct narration hints for metro/railway travel and common food
  descriptors, plus additional recognizable Indian shopping, travel, and food
  merchants. Known merchant matches still take precedence over generic hints;
  Metro Cash & Carry is treated as shopping.

## PDF reporting and transfer categorization follow-up

- Rebuilt the MasterAnalysis PDF with the MoneyTrail logo, purple styling,
  embedded rupee-capable fonts, compact metric cards, and non-overlapping donut
  and chart layouts. Added raw parsed debit/credit totals alongside eligible
  spending/receipts so transfer exclusions are explicit.
- Added top payees, biggest expenses, rising-category comparisons when three
  prior equal periods exist, and a compact chronological transaction table
  with payee names instead of an empty time column.
- Reworded absent statement checks as plain-language verification outcomes.
- Extended the named-person fallback to UPI P2A narrations. This prevents
  high-confidence generic transfer predictions for ordinary person-to-person
  payments from silently removing those debits from spending. Upload data is
  still not used to train or update the model.
- Kept low-confidence transfer predictions in Needs review without treating
  them as confirmed own-account transfers. Debit review rows remain visible as
  outflow; review-marked credits are held out of confirmed external receipts.
- Made payee-key extraction return an empty key when narrations contain no
  stable merchant tokens, preventing malformed descriptions from breaking PDF
  payee summaries.
- Added focused tests for P2A named-payee handling, comparable-period rise
  thresholds, and PDF totals/sections. Verification against the supplied CSV
  confirmed parsed raw totals still reconcile with the statement dataset;
  the dashboard now separates those raw totals from eligible spending.
- Unpurposed UPI/IMPS payments with a two- or three-part, person-like payee
  now default to Miscellaneous. Business-like payees and ambiguous narrations
  remain eligible for model prediction or review.
- Added regression tests for the requested merchant/narration examples, the
  Metro Cash & Carry exception, and person-name fallback behavior.
- Re-scanned the supplied statement locally in the app. No transaction text
  or personal totals were saved to this log. These rule-based changes are not
  a measured model-accuracy score; labeled real evaluation data is still
  unavailable and uploads are not used for training.
- All 31 unit tests pass; JavaScript syntax and updated Python modules compile.

## 2026-12-31 logo and source-specific corrections

- Added the supplied MoneyTrail mark as a local SVG header logo and favicon.
- Made UPI/P2M payee extraction retain the complete source name rather than
  grouping every payee by its first token. Matching also recognizes the exact
  multi-word source in compatible narration formats.
- Kept category corrections in the current upload session only, and show how
  many matching transactions were updated. The model is not retrained.
- Tested the source-specific correction in the browser with the supplied
  statement; only exact source matches changed. No transaction text or
  spending totals were written to this log.
- All 32 unit tests pass; Python compilation and JavaScript syntax checks pass.

## 2026-12-31 category navigation and responsive charts

- Added previous/next controls for Day, Week, Month, and Year, bounded by the
  statement date range and hidden for Custom.
- Kept category counts and shares tied to the selected duration. Selecting a
  category filters review rows to that period; Needs review is available as a
  filter and its count matches the displayed transactions.
- Verified the share counter replays from zero with normal motion preferences
  and respects reduced-motion settings.
- Confined chart tooltips to their chart areas to prevent narrow-screen
  overflow. Checked mobile and tablet layouts in the browser.
- All 32 `unittest` cases pass and `node --check static/app.js` succeeds.

## 2027-01-01 lightweight categorizer and repository URL repair

- Applied `moneytrail-fix.patch` with `git apply --3way` on the
  `lightweight-categorizer` branch; Git reported no conflicts. No files under
  `static/` were changed.
- Removed SetFit/model loading from the web app and CLI, removed the trainer
  and its tests/dependency file, and retained local rule/merchant matching and
  session-only payee corrections. Removed stale model documentation and
  configuration.
- The previous repository URL redirected to the renamed
  `imtanmoyd/moneytrail_app` repository. Updated this clone's `origin`, verified
  that it resolves to the remote `main`, and changed the README clone URL to
  the canonical repository URL.
- A clean Python 3.11 environment could not install the patch's
  `numpy==2.6.0` pin because that release requires Python 3.12. Changed the
  runtime pin to `numpy==2.4.6`, added Uvicorn to runtime dependencies, then
  installed `requirements-dev.txt` successfully in a fresh environment.
- The first pytest run had four legacy failures: two expected filtered
  cash-flow totals and two expected model-based categories/confidence. Updated
  only those four tests to assert statement-wide totals and the model-free
  default. The complete suite then passed (24 tests).
- Removed the ignored local SetFit and joblib model artifacts; no bank
  statement files were touched. Changes remain uncommitted and unpushed pending
  user approval.
- A live categorization check exposed that `UPI/DR/<merchant>/<reference>`
  narrations were reading the reference as the payee. Split DR/CR extraction
  from P2M/P2A extraction and verified a synthetic Swiggy scan now categorizes
  as Food & Dining.
- Started the app with the fresh environment. The home page returned HTTP 200;
  a synthetic scan returned HTTP 200 with the expected category, and its
  in-memory session cleared successfully.

## 2027-01-01 investment visibility in MasterAnalysis

- Investment debits now count as eligible spending, so the selected-period
  category breakdown, share chart, total-spent card, trend, and rising-category
  comparison include them. The cash-flow chart still shows investments as a
  separate series instead of adding them to its non-investment debit series.
- Verified through a synthetic API scan that a ₹100 investment appears as
  ₹100 in the Investments category and total spent, and as ₹100 only in the
  separate investment flow. Cleared the in-memory test session afterward.
- All 24 pytest tests pass; no files under `static/` were changed.

## 2027-01-01 hosted site documentation

- Verified the live Vercel homepage at `https://moneytrail-pied.vercel.app`.
- Updated the root README with the hosted link and clarified that uploads to
  the hosted backend are sent to Vercel; local operation keeps processing on
  the user's own computer.
- Updated the README live-site link to `https://mflowfin.vercel.app/` after
  verifying that the new deployment responds.

## 2027-01-01 mflowfin rebrand

- Rebranded the active application, backend metadata, analysis exports,
  report filenames, CLI commands, and Python package as `mflowfin`.
- Updated the site wordmark and local font styling to a heavier, more
  characterful system-font stack; no external font service was added.
- Kept prior log entries historically accurate. The GitHub repository slug
  was subsequently renamed to `mflowfin`, and its homepage now points to
  `https://mflowfin.vercel.app/`.

## 2027-01-01 README and demo captures

- Rewrote the README with the live app and repository links, feature overview,
  Windows/macOS/Linux setup, CLI use, privacy notes, and tests.
- Added a fictional demo statement and four desktop screenshots. Each PNG is
  fixed at 1440x900 and contains only synthetic transactions.
