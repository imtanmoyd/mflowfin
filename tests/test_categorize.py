import unittest

import pandas as pd

from moneytrail.categorize import (
    NEEDS_REVIEW,
    categorize_transactions,
    matches_payee_source,
    payee_key,
)


def transaction_rows(descriptions, directions=None):
    directions = directions or ["debit"] * len(descriptions)
    return pd.DataFrame(
        {
            "source_row": range(1, len(descriptions) + 1),
            "date": pd.to_datetime(["2026-12-01"] * len(descriptions)),
            "time": [None] * len(descriptions),
            "description": descriptions,
            "direction": directions,
            "amount": [100.0] * len(descriptions),
            "debit": [100.0 if direction == "debit" else 0.0 for direction in directions],
            "credit": [100.0 if direction == "credit" else 0.0 for direction in directions],
            "balance": [None] * len(descriptions),
            "own_account_transfer": [False] * len(descriptions),
            "is_spending": [direction == "debit" for direction in directions],
        }
    )


class CategorizerTests(unittest.TestCase):
    def test_clear_rules_and_known_merchants_precede_model(self):
        rows = transaction_rows(
            [
                "ATM CASH WITHDRAWAL",
                "MONTHLY SALARY",
                "UPI/DR/TRANSFER TO OWN A/C/REF",
                "BANK EMI PAYMENT",
                "SIP MUTUAL FUND",
                "UPI/DR/SWIGGY/ORDER",
            ],
            ["debit", "credit", "debit", "debit", "debit", "debit"],
        )

        class ModelMustNotRun:
            def predict(self, texts):
                raise AssertionError(
                    f"Rules and merchant matching should run first for {len(texts)} rows."
                )

        categorized = categorize_transactions(rows, ModelMustNotRun())
        self.assertEqual(
            categorized["category"].tolist(),
            [
                "Cash Withdrawal",
                "Income",
                "Self Transfer",
                "Rent & EMI",
                "Investments",
                "Food & Dining",
            ],
        )
        self.assertFalse(bool(categorized.loc[2, "is_spending"]))
        self.assertTrue(bool(categorized.loc[4, "is_spending"]))

    def test_zerodha_merchant_rule_overrides_model_transfer_prediction(self):
        rows = transaction_rows(
            ["UPI/DR/ZERODHA BROKING LTD/REF123", "ICICI BANK AUTO-DEBIT"]
        )

        class ModelWithFallback:
            def predict(self, texts):
                return ["Internal Transfer"] * len(texts)

            def predict_proba(self, texts):
                return [[0.95, 0.05]] * len(texts)

        categorized = categorize_transactions(rows, ModelWithFallback())
        self.assertEqual(
            categorized["category"].tolist(),
            ["Investments", "Self Transfer"],
        )
        self.assertEqual(categorized.loc[0, "category_origin"], "merchant match")
        self.assertFalse(bool(categorized.loc[0, "own_account_transfer"]))
        self.assertTrue(bool(categorized.loc[0, "is_spending"]))

    def test_common_narration_hints_precede_model(self):
        rows = transaction_rows(
            [
                "UPI/DR/DELHI METRO/REF123",
                "UPI/DR/INDIAN RAILWAYS/REF456",
                "UPI/DR/AMAZON/REF789",
                "UPI/DR/FLIPKART/REF101",
                "UPI/DR/MEESHO/REF112",
                "UPI/DR/CAFE COFFEE DAY/REF131",
                "UPI/DR/FOOD COURT/REF415",
                "UPI/DR/METRO CASH AND CARRY/REF161",
            ]
        )

        class ModelMustNotRun:
            def predict(self, texts):
                raise AssertionError("Clear narration hints should bypass the model.")

        categorized = categorize_transactions(rows, ModelMustNotRun())
        self.assertEqual(
            categorized["category"].tolist(),
            [
                "Transport & Travel",
                "Transport & Travel",
                "Shopping",
                "Shopping",
                "Shopping",
                "Food & Dining",
                "Food & Dining",
                "Shopping",
            ],
        )

    def test_person_payment_without_purpose_defaults_to_miscellaneous(self):
        rows = transaction_rows(["UPI/DR/Alice Sharma/REF123"])

        class ConfidentModel:
            def predict(self, texts):
                return ["Food & Dining"] * len(texts)

            def predict_proba(self, texts):
                return [[0.95, 0.05] for _ in texts]

        categorized = categorize_transactions(rows, ConfidentModel())
        self.assertEqual(categorized.loc[0, "category"], "Miscellaneous")
        self.assertEqual(categorized.loc[0, "category_origin"], "person-to-person fallback")
        self.assertFalse(bool(categorized.loc[0, "needs_review"]))
        self.assertTrue(bool(categorized.loc[0, "is_spending"]))

    def test_upi_p2a_person_payment_does_not_get_model_transfer_label(self):
        description = "UPI/P2A/123456789012/Alice Sharma/HDFC BANK/remarks"
        rows = transaction_rows([description])

        class ModelMustNotRun:
            def predict(self, texts):
                raise AssertionError("A named P2A payee should use the person fallback.")

        categorized = categorize_transactions(rows, ModelMustNotRun())
        self.assertEqual(categorized.loc[0, "category"], "Miscellaneous")
        self.assertEqual(categorized.loc[0, "category_origin"], "person-to-person fallback")
        self.assertEqual(payee_key(description), "alice sharma")
        self.assertTrue(bool(categorized.loc[0, "is_spending"]))
        self.assertFalse(bool(categorized.loc[0, "own_account_transfer"]))

    def test_low_confidence_transfer_suggestion_stays_reviewable_and_counts_as_debit(self):
        rows = transaction_rows(["UPI/DR/NEFTTRF/REF123"])

        class UncertainTransferModel:
            def predict(self, texts):
                return ["Internal Transfer"] * len(texts)

            def predict_proba(self, texts):
                return [[0.55, 0.45] for _ in texts]

        categorized = categorize_transactions(rows, UncertainTransferModel())
        self.assertEqual(categorized.loc[0, "category"], NEEDS_REVIEW)
        self.assertEqual(categorized.loc[0, "suggested_category"], "Self Transfer")
        self.assertFalse(bool(categorized.loc[0, "own_account_transfer"]))
        self.assertTrue(bool(categorized.loc[0, "is_spending"]))

    def test_session_correction_applies_to_each_matching_payee(self):
        rows = transaction_rows(
            [
                "UPI/P2M/12345/ACME BAZ/HDFC BANK/remarks",
                "UPI/P2M/45678/ACME BAZ/HDFC BANK/remarks",
                "UPI/P2M/78910/ACME BANK/HDFC BANK/remarks",
            ]
        )
        rows.loc[0, "own_account_transfer"] = True

        class ModelWithFallback:
            def predict(self, texts):
                return ["Miscellaneous"] * len(texts)

            def predict_proba(self, texts):
                return [[0.9, 0.1]] * len(texts)

        categorized = categorize_transactions(
            rows,
            ModelWithFallback(),
            corrections={"acme baz": "Groceries"},
        )
        self.assertEqual(
            categorized["category"].tolist(),
            ["Groceries", "Groceries", "Miscellaneous"],
        )
        self.assertEqual(
            categorized.loc[:1, "category_origin"].tolist(),
            ["session correction", "session correction"],
        )
        self.assertEqual(categorized.loc[2, "category_origin"], "model")
        self.assertFalse(bool(categorized.loc[0, "own_account_transfer"]))
        self.assertTrue(bool(categorized.loc[0, "is_spending"]))

    def test_upi_p2m_source_key_matches_only_the_selected_source(self):
        source = "UPI/P2M/613612820873/Indian Cl/HDFC BANK/remarks//P2V"

        self.assertEqual(payee_key(source), "indian cl")
        self.assertTrue(matches_payee_source(source, "indian cl"))
        self.assertTrue(matches_payee_source("AUTO DEBIT INDIAN-CL SIP", "indian cl"))
        self.assertFalse(matches_payee_source("AUTO DEBIT INDIAN CL SIP", "indian"))
        self.assertFalse(
            matches_payee_source(
                "UPI/P2M/78910/Indian Bank/HDFC BANK/remarks",
                "indian cl",
            )
        )


if __name__ == "__main__":
    unittest.main()
