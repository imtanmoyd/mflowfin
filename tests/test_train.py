import tempfile
import unittest
from pathlib import Path

from sklearn.base import clone

from moneytrail.text_utils import clean_text, merchant_key
from moneytrail.train import (
    CATEGORIES,
    load_labeled_csv,
    make_grouped_folds,
    make_pipeline,
    model_searches,
    normalize_category,
)


class TrainingHelpersTests(unittest.TestCase):
    def test_cleaning_and_merchant_grouping_ignore_transaction_references(self):
        first = "UPI/DR/ACME123/coffee order 9876543210"
        second = "UPI/DR/ACME123/dinner order 1234567890"

        self.assertEqual(clean_text(first), "upi/dr/acme123/coffee order")
        self.assertEqual(merchant_key(first), "acme123")
        self.assertEqual(merchant_key(first), merchant_key(second))
        self.assertEqual(merchant_key("UPI/DR/9876543210"), "")

    def test_fine_grained_categories_map_to_requested_labels(self):
        expected = {
            "ATM & Cash": "Cash Withdrawal",
            "Eating Out": "Food & Dining",
            "Education": "Education",
            "Entertainment & Subscriptions": "Entertainment",
            "Fees & Interest": "Bills & Utilities",
            "Groceries": "Groceries",
            "Hospital & Medical": "Health",
            "Income & Deposits": "Income",
            "Insurance": "Insurance",
            "Internal Transfer": "Self Transfer",
            "Investments & Savings Transfer": "Investments",
            "Kids Activities": "Miscellaneous",
            "Loan Payment": "Rent & EMI",
            "Medicine & Pharmacy": "Health",
            "Personal Care": "Personal Care",
            "Rent & Mortgage": "Rent & EMI",
            "Salary": "Income",
            "Shopping & Clothing": "Shopping",
            "Transportation & Gas": "Transport & Travel",
            "Travel": "Transport & Travel",
            "Utilities": "Bills & Utilities",
        }
        for source_label, expected_label in expected.items():
            with self.subTest(source_label=source_label):
                self.assertEqual(normalize_category(source_label), expected_label)
        for category in CATEGORIES:
            with self.subTest(canonical_category=category):
                self.assertEqual(normalize_category(category), category)
        self.assertEqual(normalize_category("unmapped category"), "Miscellaneous")

    def test_grouped_folds_never_split_a_merchant(self):
        texts = []
        labels = []
        groups = []
        for category in CATEGORIES:
            for merchant_number in range(6):
                narration = f"upi/dr/{category.lower()}merchant{merchant_number}/purchase"
                texts.append(narration)
                labels.append(category)
                groups.append(merchant_key(narration))

        folds = make_grouped_folds(texts, labels, groups)
        for train_indices, validation_indices in folds:
            train_merchants = {groups[index] for index in train_indices}
            validation_merchants = {groups[index] for index in validation_indices}
            self.assertFalse(train_merchants & validation_merchants)

    def test_all_search_parameters_apply_to_their_pipelines(self):
        for _, estimator, parameter_grids in model_searches():
            pipeline = make_pipeline(estimator)
            for parameter_grid in parameter_grids:
                parameters = {
                    name: values[0] for name, values in parameter_grid.items()
                }
                clone(pipeline).set_params(**parameters)

    def test_training_csv_requires_text_and_category_columns(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "unlabelled.csv"
            path.write_text("description,amount\nshop,42\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "text and category"):
                load_labeled_csv(path, "Training")


if __name__ == "__main__":
    unittest.main()
