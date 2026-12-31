import argparse
import json
from pathlib import Path

import joblib
import matplotlib
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import (
    ConfusionMatrixDisplay,
    classification_report,
    f1_score,
    make_scorer,
)
from sklearn.model_selection import (
    GridSearchCV,
    StratifiedGroupKFold,
)
from sklearn.naive_bayes import ComplementNB
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC
from sklearn.linear_model import LogisticRegression

from .text_utils import clean_text, merchant_key


matplotlib.use("Agg")
import matplotlib.pyplot as plt


CATEGORIES = [
    "Food & Dining",
    "Groceries",
    "Shopping",
    "Transport & Travel",
    "Bills & Utilities",
    "Rent & EMI",
    "Health",
    "Education",
    "Entertainment",
    "Personal Care",
    "Investments",
    "Insurance",
    "Cash Withdrawal",
    "Miscellaneous",
    "Income",
    "Self Transfer",
]
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RESULTS_DIR = PROJECT_ROOT / "results"
CATEGORY_ALIASES = {
    "eating out": "Food & Dining",
    "food": "Food & Dining",
    "food dining": "Food & Dining",
    "food and dining": "Food & Dining",
    "groceries": "Groceries",
    "grocery": "Groceries",
    "shopping clothing": "Shopping",
    "shopping and clothing": "Shopping",
    "shopping": "Shopping",
    "transportation gas": "Transport & Travel",
    "transportation and gas": "Transport & Travel",
    "travel": "Transport & Travel",
    "transport": "Transport & Travel",
    "transport travel": "Transport & Travel",
    "transport and travel": "Transport & Travel",
    "utilities": "Bills & Utilities",
    "fees interest": "Bills & Utilities",
    "fees and interest": "Bills & Utilities",
    "bills": "Bills & Utilities",
    "bills utilities": "Bills & Utilities",
    "bills and utilities": "Bills & Utilities",
    "rent mortgage": "Rent & EMI",
    "rent and mortgage": "Rent & EMI",
    "loan payment": "Rent & EMI",
    "rent emi": "Rent & EMI",
    "health": "Health",
    "hospital medical": "Health",
    "hospital and medical": "Health",
    "medicine pharmacy": "Health",
    "medicine and pharmacy": "Health",
    "education": "Education",
    "entertainment": "Entertainment",
    "entertainment subscriptions": "Entertainment",
    "entertainment and subscriptions": "Entertainment",
    "personal care": "Personal Care",
    "investments savings transfer": "Investments",
    "investments and savings transfer": "Investments",
    "investments savings": "Investments",
    "investments and savings": "Investments",
    "investments": "Investments",
    "savings": "Investments",
    "insurance": "Insurance",
    "atm cash": "Cash Withdrawal",
    "cash atm": "Cash Withdrawal",
    "cash withdrawal": "Cash Withdrawal",
    "kids activities": "Miscellaneous",
    "miscellaneous": "Miscellaneous",
    "other": "Miscellaneous",
    "income deposits": "Income",
    "income and deposits": "Income",
    "income": "Income",
    "salary": "Income",
    "internal transfer": "Self Transfer",
    "self transfer": "Self Transfer",
}
N_SPLITS = 5
RANDOM_STATE = 42


def normalize_category(value: object) -> str:
    normalized = " ".join(
        "".join(
            character.lower() if character.isalnum() else " "
            for character in str(value)
        ).split()
    )
    return CATEGORY_ALIASES.get(normalized, "Miscellaneous")


def load_labeled_csv(path: Path, description: str) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"{description} CSV not found: {path}")

    frame = pd.read_csv(path)
    missing = {"text", "category"} - set(frame.columns)
    if missing:
        raise ValueError(
            f"{description} CSV must contain text and category columns; "
            f"missing: {', '.join(sorted(missing))}"
        )
    if frame.empty:
        raise ValueError(f"{description} CSV has no rows: {path}")
    if frame["text"].isna().any() or frame["category"].isna().any():
        raise ValueError(f"{description} CSV contains blank text or category values.")
    if frame["category"].astype(str).str.strip().eq("").any():
        raise ValueError(f"{description} CSV contains blank category values.")

    frame = frame.copy()
    frame["clean_text"] = frame["text"].map(clean_text)
    if frame["clean_text"].eq("").any():
        raise ValueError(f"{description} CSV contains narrations that are empty after cleaning.")
    frame["category"] = frame["category"].map(normalize_category)
    return frame


def make_pipeline(model) -> Pipeline:
    features = FeatureUnion(
        [
            (
                "word",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    min_df=1,
                    sublinear_tf=True,
                    max_features=100_000,
                ),
            ),
            (
                "char",
                TfidfVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    min_df=1,
                    sublinear_tf=True,
                    max_features=100_000,
                ),
            ),
        ]
    )
    return Pipeline([("features", features), ("model", model)])


def model_searches():
    vectorizer_grid = {
        "features__word__ngram_range": [(1, 1), (1, 2)],
        "features__char__ngram_range": [(2, 5), (3, 5)],
    }
    return [
        (
            "Logistic Regression",
            LogisticRegression(max_iter=2_000, solver="lbfgs"),
            [
                {
                    **vectorizer_grid,
                    "model__C": [0.1, 1.0, 10.0],
                    "model__class_weight": [None, "balanced"],
                }
            ],
        ),
        (
            "Calibrated Linear SVM",
            CalibratedClassifierCV(
                estimator=LinearSVC(),
                method="sigmoid",
                cv=3,
            ),
            [
                {
                    **vectorizer_grid,
                    "model__estimator__C": [0.1, 1.0, 10.0],
                    "model__estimator__class_weight": [None, "balanced"],
                }
            ],
        ),
        (
            "Complement Naive Bayes",
            ComplementNB(),
            [
                {
                    **vectorizer_grid,
                    "model__alpha": [0.1, 0.5, 1.0],
                    "model__norm": [False, True],
                }
            ],
        ),
    ]


def make_grouped_folds(texts, labels, groups):
    if len(set(groups)) < N_SPLITS:
        raise ValueError(
            f"Grouped 5-fold validation needs at least {N_SPLITS} distinct merchants; "
            f"found {len(set(groups))}."
        )
    if set(labels) != set(CATEGORIES):
        missing = sorted(set(CATEGORIES) - set(labels))
        raise ValueError(f"Training data is missing categories: {', '.join(missing)}")

    splitter = StratifiedGroupKFold(
        n_splits=N_SPLITS,
        shuffle=True,
        random_state=RANDOM_STATE,
    )
    folds = list(splitter.split(texts, labels, groups))
    for train_indices, validation_indices in folds:
        train_merchants = {groups[index] for index in train_indices}
        validation_merchants = {groups[index] for index in validation_indices}
        if train_merchants & validation_merchants:
            raise RuntimeError("A merchant appears in both sides of a validation fold.")
    return folds


def save_evaluation(frame, predictions, output_dir: Path, evaluation_source: str):
    expected = frame["category"].to_numpy()
    report = classification_report(
        expected,
        predictions,
        labels=CATEGORIES,
        target_names=CATEGORIES,
        zero_division=0,
        output_dict=True,
    )
    report_text = classification_report(
        expected,
        predictions,
        labels=CATEGORIES,
        target_names=CATEGORIES,
        zero_division=0,
        digits=4,
    )
    (output_dir / "classification_report.txt").write_text(
        f"Evaluation source: {evaluation_source}\n"
        f"Accuracy: {report['accuracy']:.4f}\n\n{report_text}",
        encoding="utf-8",
    )
    pd.DataFrame(report).T.to_csv(output_dir / "classification_report.csv", index_label="category")

    matrix = ConfusionMatrixDisplay.from_predictions(
        expected,
        predictions,
        labels=CATEGORIES,
        display_labels=CATEGORIES,
        xticks_rotation="vertical",
        cmap="Blues",
        colorbar=False,
    )
    matrix.figure_.tight_layout()
    matrix.figure_.savefig(output_dir / "confusion_matrix.png", dpi=160)
    plt.close(matrix.figure_)

    wrong = frame.loc[expected != predictions, ["text", "category"]].copy()
    wrong.insert(0, "source_row", frame.index[expected != predictions])
    wrong = wrong.rename(columns={"category": "expected_category"})
    wrong["predicted_category"] = predictions[expected != predictions]
    wrong.to_csv(output_dir / "wrong_predictions.csv", index=False)


def run_training(
    data_path: Path,
    real_path: Path | None,
    models_dir: Path,
    results_dir: Path,
):
    training = load_labeled_csv(data_path, "Training")
    if real_path is not None and data_path.resolve() == real_path.resolve():
        raise ValueError("The final-test CSV must be separate from the training CSV.")
    evaluation = (
        load_labeled_csv(real_path, "Final test") if real_path is not None else None
    )
    texts = training["clean_text"].to_numpy()
    labels = training["category"].to_numpy()
    groups = training["text"].map(merchant_key).to_numpy()
    folds = make_grouped_folds(texts, labels, groups)
    scorer = make_scorer(
        f1_score,
        labels=CATEGORIES,
        average="macro",
        zero_division=0,
    )

    models_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    comparison = []
    best_name = None
    best_search = None

    for name, estimator, parameter_grid in model_searches():
        search = GridSearchCV(
            estimator=make_pipeline(estimator),
            param_grid=parameter_grid,
            scoring=scorer,
            cv=folds,
            n_jobs=-1,
            refit=True,
            error_score="raise",
            return_train_score=False,
        )
        search.fit(texts, labels, groups=groups)
        comparison.append(
            {
                "model": name,
                "best_cv_macro_f1": search.best_score_,
                "best_params": json.dumps(search.best_params_, sort_keys=True),
            }
        )
        if best_search is None or search.best_score_ > best_search.best_score_:
            best_name = name
            best_search = search

    comparison_frame = pd.DataFrame(comparison).sort_values(
        "best_cv_macro_f1", ascending=False
    )
    comparison_frame.to_csv(results_dir / "model_comparison.csv", index=False)
    joblib.dump(best_search.best_estimator_, models_dir / "moneytrail.joblib")
    if evaluation is not None:
        predictions = best_search.best_estimator_.predict(
            evaluation["clean_text"].to_numpy()
        )
        save_evaluation(
            evaluation,
            predictions,
            results_dir,
            str(real_path),
        )
    return best_name, float(best_search.best_score_)


def main():
    parser = argparse.ArgumentParser(
        description="Train and evaluate MoneyTrail's grouped-CV narration classifier."
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=DATA_DIR / "train.csv",
        help="Labeled training CSV (default: data/train.csv).",
    )
    parser.add_argument(
        "--real",
        type=Path,
        help=(
            "Optional separate held-out labelled CSV for final evaluation. "
            "If omitted, no final-test metrics are produced."
        ),
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=PROJECT_ROOT / "models",
        help="Model output directory (default: models).",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=RESULTS_DIR / "training",
        help="Training evaluation output directory (default: results/training).",
    )
    args = parser.parse_args()

    best_name, best_score = run_training(
        args.data,
        args.real,
        args.models_dir,
        args.results_dir,
    )
    print(f"Selected on grouped cross-validation: {best_name}")
    print(f"Best grouped CV macro-F1: {best_score:.4f}")
    print(f"Model: {args.models_dir / 'moneytrail.joblib'}")
    print(f"Evaluation outputs: {args.results_dir}")
    if args.real is None:
        print("No held-out labelled CSV supplied; final-test metrics were not produced.")


if __name__ == "__main__":
    main()
