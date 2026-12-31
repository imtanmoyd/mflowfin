import csv
import io
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import pdfplumber
import xlrd
import xlwt
from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from moneytrail.parser import parse_statement, statement_checks
from moneytrail.predict import (
    add_model_categories,
    category_spending_alerts,
    dataset_fingerprint,
    dataset_similarity,
    has_three_month_history,
    narration_match_ratio,
)
from moneytrail.report import (
    OUTPUT_BASENAMES,
    SORTED_TRANSACTIONS_BASENAME,
    UNCLASSIFIED_OUTPUT_BASENAMES,
    sort_transactions_chronologically,
    write_result_files,
    write_sorted_transactions_csv,
)


HEADER = ["Tran Date", "Chq No", "Particulars", "DR", "CR", "BAL", "SOL"]
TRANSACTIONS = [
    ["05-01-2026", "", "UPI/DR/CAFE/food order", "100.00", "", "900.00", "1"],
    ["06-01-2026", "", "SALARY", "", "500.00", "1400.00", "1"],
    ["07-01-2026", "", "TRANSFER TO OWN ACCOUNT", "50.00", "", "1350.00", "1"],
]


def statement_rows():
    return [["Statement metadata"], HEADER, *TRANSACTIONS]


def csv_statement():
    output = io.StringIO()
    csv.writer(output).writerows(statement_rows())
    return output.getvalue().encode("utf-8")


def xlsx_statement():
    workbook = Workbook()
    sheet = workbook.active
    for row in statement_rows():
        sheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def xls_statement():
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("Statement")
    for row_index, row in enumerate(statement_rows()):
        for column_index, value in enumerate(row):
            sheet.write(row_index, column_index, value)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def pdf_statement():
    output = io.BytesIO()
    document = SimpleDocTemplate(output)
    table = Table([HEADER, *TRANSACTIONS], repeatRows=1)
    table.setStyle(
        TableStyle(
            [("GRID", (0, 0), (-1, -1), 0.5, colors.black)]
        )
    )
    document.build([table])
    return output.getvalue()


class StatementParserTests(unittest.TestCase):
    def test_same_day_order_uses_running_balance_when_source_is_reversed(self):
        rows = pd.DataFrame(
            [
                {
                    "source_row": 1,
                    "date": pd.Timestamp("2026-12-31"),
                    "description": "later credit",
                    "debit": 0.0,
                    "credit": 200.0,
                    "balance": 1100.0,
                },
                {
                    "source_row": 2,
                    "date": pd.Timestamp("2026-12-31"),
                    "description": "earlier debit",
                    "debit": 100.0,
                    "credit": 0.0,
                    "balance": 900.0,
                },
            ]
        )
        ordered = sort_transactions_chronologically(rows)
        self.assertEqual(
            ordered["description"].tolist(),
            ["earlier debit", "later credit"],
        )

    def test_balance_breaks_ties_when_same_day_times_are_equal(self):
        rows = pd.DataFrame(
            [
                {
                    "source_row": 1,
                    "date": pd.Timestamp("2026-12-31"),
                    "time": "09:00:00",
                    "description": "later credit",
                    "debit": 0.0,
                    "credit": 200.0,
                    "balance": 1100.0,
                },
                {
                    "source_row": 2,
                    "date": pd.Timestamp("2026-12-31"),
                    "time": "09:00:00",
                    "description": "earlier debit",
                    "debit": 100.0,
                    "credit": 0.0,
                    "balance": 900.0,
                },
            ]
        )
        ordered = sort_transactions_chronologically(rows)
        self.assertEqual(
            ordered["description"].tolist(),
            ["earlier debit", "later credit"],
        )

    def test_parser_preserves_a_separate_time_column(self):
        rows = [
            ["Tran Date", "Time", "Particulars", "DR", "CR", "BAL"],
            ["31-12-2026", "09:15", "Morning purchase", "10.00", "", "90.00"],
            ["31-12-2026", "01:45 PM", "Afternoon purchase", "20.00", "", "70.00"],
        ]
        output = io.StringIO()
        csv.writer(output).writerows(rows)
        parsed = parse_statement(output.getvalue().encode(), filename="times.csv")
        ordered = sort_transactions_chronologically(parsed.transactions)
        self.assertEqual(
            ordered["time"].tolist(),
            ["09:15:00", "13:45:00"],
        )

    def test_parser_uses_one_date_format_for_the_whole_file(self):
        rows = [
            ["Tran Date", "Particulars", "DR", "CR", "BAL"],
            ["01-02-2026", "First date format", "10", "", "90"],
            ["2026-02-02", "Mixed date format", "10", "", "80"],
        ]
        output = io.StringIO()
        csv.writer(output).writerows(rows)
        parsed = parse_statement(output.getvalue().encode(), filename="mixed.csv")
        self.assertEqual(len(parsed.transactions), 1)
        self.assertEqual(parsed.transactions.iloc[0]["date"], pd.Timestamp("2026-02-01"))
        self.assertEqual(parsed.skipped_rows, {"missing_or_invalid_date": 1})

    def test_same_statement_parses_from_csv_xls_xlsx_and_pdf(self):
        sources = {
            ".csv": csv_statement(),
            ".xls": xls_statement(),
            ".xlsx": xlsx_statement(),
            ".pdf": pdf_statement(),
        }
        results = {
            extension: parse_statement(contents, filename=f"fixture{extension}")
            for extension, contents in sources.items()
        }

        for result in results.values():
            self.assertEqual(len(result.transactions), 3)
            self.assertEqual(result.skipped_rows, {})
            self.assertEqual(float(result.transactions["debit"].sum()), 150.0)
            self.assertEqual(float(result.transactions["credit"].sum()), 500.0)
            self.assertTrue(statement_checks(result)["running_balance"])
            self.assertTrue(result.opening_balance_inferred)
            own_transfer = result.transactions.loc[
                result.transactions["own_account_transfer"]
            ]
            self.assertEqual(len(own_transfer), 1)
            self.assertFalse(bool(own_transfer.iloc[0]["is_spending"]))

        reference = results[".csv"].transactions
        for result in list(results.values())[1:]:
            self.assertEqual(dataset_similarity(reference, result.transactions), 1.0)
            self.assertEqual(narration_match_ratio(reference, result.transactions), 1.0)
            self.assertEqual(
                dataset_fingerprint(reference),
                dataset_fingerprint(result.transactions),
            )

    def test_result_exports_are_csv_legacy_xls_and_pdf(self):
        parsed = parse_statement(csv_statement(), filename="fixture.csv")
        transactions = parsed.transactions.iloc[::-1].copy()
        transactions["category"] = [
            "Food & Dining",
            "Income",
            "Transport & Travel",
        ]
        transactions["model_category"] = ["Groceries", "Salary", "Travel"]
        transactions["prediction_confidence"] = [0.91, 0.72, 0.84]
        transactions["needs_review"] = False
        transactions["category_alert"] = False

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "dataset_test"
            paths = write_result_files(
                transactions, output_directory, [], parsed, []
            )

            self.assertEqual(
                {path.suffix for path in paths}, {".csv", ".xls", ".pdf"}
            )
            self.assertEqual({path.name for path in paths}, set(OUTPUT_BASENAMES))
            csv_result = pd.read_csv(output_directory / paths[0].name)
            xls_sheet = xlrd.open_workbook(
                output_directory / "moneytrail_categorized_transactions.xls"
            ).sheet_by_index(0)
            pdf_result = (
                output_directory / "moneytrail_categorized_report.pdf"
            ).read_bytes()
            self.assertEqual(len(csv_result), 3)
            self.assertTrue(pd.to_datetime(csv_result["date"]).is_monotonic_increasing)
            self.assertEqual(
                csv_result["description"].tolist(),
                parsed.transactions.sort_values(["date", "source_row"])[
                    "description"
                ].tolist(),
            )
            self.assertEqual(xls_sheet.nrows, 4)
            self.assertTrue(pdf_result.startswith(b"%PDF-"))
            with pdfplumber.open(output_directory / paths[2].name) as pdf:
                pdf_text = "\n".join(
                    page.extract_text() or "" for page in pdf.pages
                )
            self.assertIn("Model label", pdf_text)
            self.assertIn("Confidence", pdf_text)
            with self.assertRaises(FileExistsError):
                write_result_files(transactions, output_directory, [], parsed, [])
            overwritten_paths = write_result_files(
                transactions, output_directory, [], parsed, [], overwrite=True
            )
            self.assertEqual(len(overwritten_paths), 3)

    def test_unclassified_exports_are_named_and_labeled_as_unclassified(self):
        parsed = parse_statement(csv_statement(), filename="fixture.csv")
        transactions = parsed.transactions.copy()
        transactions["category"] = "Not categorized (model unavailable)"
        transactions["category_alert"] = False

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "results"
            paths = write_result_files(
                transactions,
                output_directory,
                [],
                parsed,
                [],
                categorized=False,
            )

            self.assertEqual(
                {path.name for path in paths}, set(UNCLASSIFIED_OUTPUT_BASENAMES)
            )
            self.assertNotEqual(
                set(UNCLASSIFIED_OUTPUT_BASENAMES), set(OUTPUT_BASENAMES)
            )
            csv_result = pd.read_csv(paths[0])
            self.assertEqual(
                set(csv_result["category"]),
                {"Not categorized (model unavailable)"},
            )
            with pdfplumber.open(paths[2]) as pdf:
                pdf_text = "\n".join(
                    page.extract_text() or "" for page in pdf.pages
                )
            self.assertIn("not categorized", pdf_text.lower())
            self.assertIn("not classified", pdf_text.lower())

    def test_simple_csv_export_is_sorted_by_date_and_preserves_same_day_order(self):
        parsed = parse_statement(csv_statement(), filename="fixture.csv")
        transactions = parsed.transactions.iloc[::-1].copy()

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = write_sorted_transactions_csv(
                transactions, Path(temporary_directory)
            )

            self.assertEqual(output_path.name, SORTED_TRANSACTIONS_BASENAME)
            exported = pd.read_csv(output_path, parse_dates=["Date"])
            self.assertEqual(
                list(exported.columns),
                ["Date", "Description", "Debit", "Credit", "Balance"],
            )
            self.assertTrue(exported["Date"].is_monotonic_increasing)
            self.assertEqual(
                exported["Description"].tolist(),
                parsed.transactions.sort_values(["date", "source_row"])[
                    "description"
                ].tolist(),
            )

    def test_fine_grained_predictions_map_to_moneytrail_categories(self):
        parsed = parse_statement(csv_statement(), filename="fixture.csv")
        transactions = parsed.transactions.copy()
        transactions.loc[0, "description"] = "UPI/DR/ACME123/REF123"

        class FineGrainedModel:
            def predict(self, texts):
                labels = ["Groceries"] * len(texts)
                return labels

            def predict_proba(self, texts):
                return [[0.9, 0.1] for _ in texts]

        categorized = add_model_categories(
            transactions,
            FineGrainedModel(),
        )

        self.assertEqual(
            categorized["category"].tolist(),
            ["Groceries", "Income", "Self Transfer"],
        )

    def test_confident_transfer_is_excluded_but_low_confidence_stays_reviewable(self):
        rows = [
            HEADER,
            ["05-01-2026", "", "UPI recipient one", "100.00", "", "900.00", "1"],
            ["06-01-2026", "", "UPI recipient two", "200.00", "", "700.00", "1"],
        ]
        output = io.StringIO()
        csv.writer(output).writerows(rows)
        parsed = parse_statement(
            output.getvalue().encode("utf-8"), filename="transfers.csv"
        )

        class ConfidenceModel:
            def predict(self, _texts):
                return ["Internal Transfer"] * len(_texts)

            def predict_proba(self, _texts):
                probabilities = [[0.9, 0.1], [0.55, 0.45]]
                return probabilities[: len(_texts)]

        categorized = add_model_categories(parsed.transactions, ConfidenceModel())

        self.assertTrue(bool(categorized.loc[0, "own_account_transfer"]))
        self.assertFalse(bool(categorized.loc[0, "is_spending"]))
        self.assertFalse(bool(categorized.loc[1, "own_account_transfer"]))
        self.assertTrue(bool(categorized.loc[1, "is_spending"]))
        self.assertTrue(bool(categorized.loc[1, "needs_review"]))

    def test_text_pdf_without_table_lines_uses_aligned_columns(self):
        output = io.BytesIO()
        document = canvas.Canvas(output)
        column_positions = [30, 110, 170, 340, 420, 500]
        rows = [
            ["Tran Date", "Chq No", "Particulars", "Debit", "Credit", "Balance"],
            ["05-01-2026", "1", "Shop debit", "100.00", "", "900.00"],
            ["06-01-2026", "2", "Salary credit", "", "500.00", "1400.00"],
        ]
        for row_index, row in enumerate(rows):
            for x_position, value in zip(column_positions, row):
                if value:
                    document.drawString(x_position, 800 - row_index * 18, value)
        document.save()

        result = parse_statement(output.getvalue(), filename="plain-text.pdf")

        self.assertEqual(len(result.transactions), 2)
        self.assertTrue(statement_checks(result)["running_balance"])

    def test_malformed_date_is_reported_as_a_skipped_row(self):
        rows = [
            HEADER,
            ["05-01-2026", "", "UPI/DR/SHOP", "100.00", "", "900.00", "1"],
            ["not-a-date", "", "UPI/DR/SHOP", "25.00", "", "875.00", "1"],
        ]
        output = io.StringIO()
        csv.writer(output).writerows(rows)

        result = parse_statement(
            output.getvalue().encode("utf-8"), filename="malformed.csv"
        )

        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.skipped_rows, {"missing_or_invalid_date": 1})

    def test_alert_uses_the_same_day_cutoff_and_spending_debits_only(self):
        rows = []
        for month in (10, 11, 12):
            rows.extend(
                [
                    {
                        "date": pd.Timestamp(2025, month, 10),
                        "category": "Food",
                        "debit": 1000.0,
                        "is_spending": True,
                    },
                    {
                        "date": pd.Timestamp(2025, month, 12),
                        "category": "Food",
                        "debit": 1000.0,
                        "is_spending": True,
                    },
                    {
                        "date": pd.Timestamp(2025, month, 20),
                        "category": "Food",
                        "debit": 5000.0,
                        "is_spending": True,
                    },
                ]
            )
        rows.extend(
            [
                {
                    "date": pd.Timestamp(2026, 1, 10),
                    "category": "Food",
                    "debit": 2601.0,
                    "is_spending": True,
                },
                {
                    "date": pd.Timestamp(2026, 1, 15),
                    "category": "Food",
                    "debit": 9000.0,
                    "is_spending": False,
                },
            ]
        )

        alerts = category_spending_alerts(pd.DataFrame(rows))

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["current_month_to_date"], 2601.0)
        self.assertEqual(alerts[0]["previous_three_month_average"], 2000.0)
        self.assertEqual(alerts[0]["through_day"], 15)

    def test_alert_requires_both_strict_increase_thresholds(self):
        rows = []
        for month in (10, 11, 12):
            rows.append(
                {
                    "date": pd.Timestamp(2025, month, 5),
                    "category": "Food",
                    "debit": 1000.0,
                    "is_spending": True,
                }
            )
        rows.append(
            {
                "date": pd.Timestamp(2026, 1, 5),
                "category": "Food",
                "debit": 1500.0,
                "is_spending": True,
            }
        )

        self.assertEqual(category_spending_alerts(pd.DataFrame(rows)), [])

    def test_alerts_require_three_prior_months(self):
        transactions = pd.DataFrame(
            [
                {
                    "date": pd.Timestamp(2025, 12, 5),
                    "category": "Food",
                    "debit": 1000.0,
                    "is_spending": True,
                },
                {
                    "date": pd.Timestamp(2026, 1, 5),
                    "category": "Food",
                    "debit": 3000.0,
                    "is_spending": True,
                },
            ]
        )

        self.assertFalse(has_three_month_history(transactions))
        self.assertEqual(category_spending_alerts(transactions), [])


if __name__ == "__main__":
    unittest.main()
