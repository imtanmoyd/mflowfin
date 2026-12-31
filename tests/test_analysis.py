from datetime import date
from io import BytesIO
import unittest

import pandas as pd
import pdfplumber
from openpyxl import load_workbook

from moneytrail.analysis import (
    build_master_analysis_workbook,
    cash_flow_breakdown,
    category_spending_summary,
    filter_transactions_by_period,
    period_bounds,
    rising_categories_for_period,
)
from moneytrail.report import build_master_analysis_pdf


class MasterAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.transactions = pd.DataFrame(
            {
                "source_row": [4, 3, 2, 1],
                "date": [
                    "2026-02-02",
                    "2026-02-01",
                    "2026-01-31",
                    "2026-01-31",
                ],
                "description": [
                    "investment contribution",
                    "travel fare",
                    "own transfer",
                    "salary",
                ],
                "category": [
                    "Investments",
                    "Transport & Travel",
                    "Self Transfer",
                    "Income",
                ],
                "debit": [250.0, 100.0, 500.0, 0.0],
                "credit": [0.0, 0.0, 50.0, 1000.0],
                "is_spending": [True, True, False, False],
                "own_account_transfer": [False, False, True, False],
            }
        )

    def test_period_bounds_cover_calendar_day_week_month_and_year(self):
        self.assertEqual(
            period_bounds("Day", date(2026, 2, 4)),
            (date(2026, 2, 4), date(2026, 2, 4)),
        )
        self.assertEqual(
            period_bounds("Week", date(2026, 2, 4)),
            (date(2026, 2, 2), date(2026, 2, 8)),
        )
        self.assertEqual(
            period_bounds("Month", date(2024, 2, 15)),
            (date(2024, 2, 1), date(2024, 2, 29)),
        )
        self.assertEqual(
            period_bounds("Year", date(2026, 8, 3)),
            (date(2026, 1, 1), date(2026, 12, 31)),
        )

    def test_custom_period_requires_valid_inclusive_bounds(self):
        self.assertEqual(
            period_bounds(
                "Custom",
                custom_start=date(2026, 1, 31),
                custom_end=date(2026, 2, 1),
            ),
            (date(2026, 1, 31), date(2026, 2, 1)),
        )
        with self.assertRaisesRegex(ValueError, "must not be after"):
            period_bounds(
                "Custom",
                custom_start=date(2026, 2, 1),
                custom_end=date(2026, 1, 31),
            )

    def test_filter_sorts_by_real_date_and_keeps_source_order_for_same_day(self):
        filtered = filter_transactions_by_period(
            self.transactions, date(2026, 1, 31), date(2026, 2, 1)
        )
        self.assertEqual(
            filtered["description"].tolist(),
            ["salary", "own transfer", "travel fare"],
        )
        self.assertTrue(filtered["date"].is_monotonic_increasing)

    def test_spending_summary_and_cash_flow_split_investment_from_debits(self):
        summary = category_spending_summary(self.transactions)
        self.assertEqual(summary["spending_inr"].sum(), 350.0)
        self.assertEqual(
            summary.set_index("category").loc["Investments", "spending_inr"],
            250.0,
        )

        flows = cash_flow_breakdown(self.transactions).set_index("flow")["amount_inr"]
        self.assertEqual(flows["Credits"], 1000.0)
        self.assertEqual(flows["Debit spending (excluding investments)"], 100.0)
        self.assertEqual(flows["Investments & savings"], 250.0)

    def test_needs_review_credit_is_not_treated_as_confirmed_external_income(self):
        transactions = self.transactions.copy()
        transactions.loc[3, "category"] = "Needs review"
        transactions["needs_review"] = [False, False, False, True]

        flows = cash_flow_breakdown(transactions).set_index("flow")["amount_inr"]
        self.assertEqual(flows["Credits"], 0.0)

    def test_rising_categories_require_three_comparable_periods_and_both_thresholds(self):
        transactions = pd.DataFrame(
            {
                "date": [
                    "2026-03-28",
                    "2026-03-30",
                    "2026-04-01",
                    "2026-04-03",
                    "2026-04-03",
                    "2026-03-28",
                    "2026-03-30",
                    "2026-04-01",
                    "2026-04-03",
                    "2026-03-28",
                    "2026-03-30",
                    "2026-04-01",
                    "2026-04-03",
                    "2026-03-28",
                    "2026-03-30",
                    "2026-04-01",
                    "2026-04-03",
                ],
                "category": (
                    ["Food & Dining"] * 5
                    + ["Shopping"] * 4
                    + ["Rent & EMI"] * 4
                    + ["Insurance"] * 4
                ),
                "debit": (
                    [100.0, 100.0, 100.0, 701.0, 600.0]
                    + [100.0, 100.0, 100.0, 620.0]
                    + [100.0, 100.0, 100.0, 600.0]
                    + [100.0, 100.0, 100.0, 120.0]
                ),
                "credit": [0.0] * 17,
                "is_spending": [True] * 17,
            }
        )

        alerts = rising_categories_for_period(
            transactions, date(2026, 4, 3), date(2026, 4, 4)
        )
        self.assertEqual(
            [alert["category"] for alert in alerts],
            ["Food & Dining", "Shopping"],
        )
        self.assertEqual(alerts[0]["previous_three_period_average_inr"], 100.0)
        self.assertEqual(alerts[0]["previous_three_period_average_inr"], 100.0)

        self.assertIsNone(
            rising_categories_for_period(
                transactions, date(2026, 4, 1), date(2026, 4, 2)
            )
        )

    def test_master_analysis_workbook_contains_charts_and_filtered_details(self):
        summary = category_spending_summary(self.transactions)
        flows = cash_flow_breakdown(self.transactions)
        contents = build_master_analysis_workbook(
            self.transactions,
            summary,
            flows,
            date(2026, 1, 31),
            date(2026, 2, 2),
        )
        workbook = load_workbook(BytesIO(contents))

        self.assertEqual(workbook.sheetnames, ["MasterAnalysis", "Credit vs Debit", "Transactions"])
        self.assertEqual(len(workbook["MasterAnalysis"]._charts), 2)
        self.assertEqual(len(workbook["Credit vs Debit"]._charts), 1)
        self.assertEqual(workbook["Transactions"].max_row, len(self.transactions) + 1)

    def test_master_analysis_pdf_separates_raw_totals_and_adds_report_sections(self):
        transactions = self.transactions.copy()
        transactions["amount"] = transactions["debit"] + transactions["credit"]
        transactions["direction"] = ["debit", "debit", "debit", "credit"]
        transactions["needs_review"] = [False, False, False, True]
        summary = category_spending_summary(transactions)
        pdf_bytes = build_master_analysis_pdf(
            transactions=transactions,
            category_summary=summary,
            trend=pd.DataFrame(
                [{"period": "2026-02", "spending_inr": 350.0}]
            ),
            period_flows=pd.DataFrame(
                [
                    {
                        "period": "2026-02",
                        "credit": 1000.0,
                        "debit": 100.0,
                        "investments": 250.0,
                    }
                ]
            ),
            cards={
                "total_spent": 350.0,
                "total_received": 1000.0,
                "net_flow": 650.0,
                "needs_review": 1,
                "transaction_count": 4,
            },
            start_date=date(2026, 1, 31),
            end_date=date(2026, 2, 2),
            statement_checks={
                "debit_total": None,
                "credit_total": None,
                "balance_math": True,
                "running_balance": None,
            },
            rising_categories=None,
        )

        with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)

        self.assertIn("MoneyTrail MasterAnalysis", text)
        self.assertIn("Raw parsed totals", text)
        self.assertIn("Debit ₹850.00", text)
        self.assertIn("Credit ₹1,050.00", text)
        self.assertIn("Self-transfer debits excluded: ₹500.00", text)
        self.assertIn("Review-marked debit rows remain included as outflow", text)
        self.assertIn("Not shown in statement", text)
        self.assertIn("Top merchants & payees", text)
        self.assertIn("Biggest expenses", text)
        self.assertIn("Rising categories", text)
        self.assertIn("Payee", text)
        self.assertNotIn("\nTime\n", text)
        self.assertNotIn("not printed", text)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
