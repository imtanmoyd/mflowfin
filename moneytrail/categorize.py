"""Categoriser: your corrections > clear rules > known names > learned similarity > default."""
import math
import re
from collections import Counter
from collections.abc import Mapping

import pandas as pd

from .text_utils import clean_text, merchant_tokens

CATEGORIES = (
    "Food & Dining", "Groceries", "Shopping", "Transport & Travel",
    "Bills & Utilities", "Rent & EMI", "Health", "Education", "Entertainment",
    "Personal Care", "Investments", "Insurance", "Cash Withdrawal",
    "Miscellaneous", "Income", "Self Transfer",
)
SIMILARITY_THRESHOLD = 0.75
NOT_SPENDING = {"Income", "Self Transfer", "Investments"}

# Matched against the payee name only, so bank names ("Airtel Payments Bank") are ignored.
_NAMES = {
    "Investments": r"zerodha|upstox|groww|iccl|indian clearing|mutual fund|sip",
    "Transport & Travel": r"metro(?! cash)|railways?|irctc|uts|uber|ola|rapido|redbus|makemytrip|indigo|motor|automobiles?|petrol|fuel|service station",
    "Shopping": r"amazon|flipkart|meesho|myntra|ajio|nykaa|snapdeal|zudio|ekart|trends|mall",
    "Groceries": r"blinkit|zepto|bigbasket|dmart|jiomart|mother dairy|grocer\w*|super ?mar\w*|bhandar|suppliers",
    "Food & Dining": r"swiggy|zomato|kfc|burger|pizza|domino\w*|mcdonald\w*|cafe|canteen|restaurant|food|bever\w*|tea|coffee|tiffin|ruti|biryani|biriyani|momo|sweets?|mistanna|bakery|kulfi|chanachur|mukhorochak|arsalan|moghal|mio amore|monginis|abarkhabo|dhaba",
    "Bills & Utilities": r"jio|airtel|vodafone|recharges?|electricity|cesc|broadband",
    "Health": r"medical|pharma\w*|medicine|homoeo|hospital|clinic|diagnostic|apollo|netmeds",
    "Education": r"school|college|university|institute|council for",
    "Entertainment": r"netflix|spotify|hotstar|jiostar|google india digital|bookmyshow|pvr|inox",
    "Insurance": r"lic|insurance",
}
# Order matters: "JioStar" and "JioMart" are checked before plain "jio" by word boundaries.
_PATTERNS = {c: re.compile(rf"\b(?:{p})\b", re.I) for c, p in _NAMES.items()}
_RULES = (
    (re.compile(r"\b(?:atm|cash withdrawal|cash wd)\b", re.I), "Cash Withdrawal"),
    (re.compile(r"\bint\.?\s*pd\b|\binterest\b|\bsalary\b|\bpayroll\b", re.I), "Income"),
    (re.compile(r"\b(?:own|self)\s+(?:account|a/?c|transfer)\b", re.I), "Self Transfer"),
    (re.compile(r"\bemi\b|\bloan (?:re)?payment\b", re.I), "Rent & EMI"),
    (re.compile(r"\brent\b", re.I), "Rent & EMI"),
)
_TITLES = {"mr", "mrs", "ms", "md", "dr"}


def payee_name(description: object) -> str:
    """The receiver/sender part of a UPI, IMPS or NEFT narration."""
    text = " ".join(str(description).split())
    parts = [part.strip() for part in text.split("/")]
    head = parts[0].upper()
    if head in {"UPI", "IMPS"} and len(parts) > 2:
        payment_type = parts[1].upper()
        if payment_type in {"P2M", "P2A"} and len(parts) > 3:
            return parts[3]
        if payment_type in {"DR", "CR"}:
            return parts[2]
    if head == "NEFT" and len(parts) > 2:
        return parts[2]
    return text


def payee_key(description: object) -> str:
    return " ".join(merchant_tokens(payee_name(description)))


def matches_payee_source(description: object, key: str) -> bool:
    return payee_key(description) == key


def match_merchant(description: object) -> str | None:
    name = clean_text(payee_name(description))
    return next((c for c, p in _PATTERNS.items() if p.search(name)), None)


def _grams(key: str) -> Counter:
    text = " ".join(word for word in key.split() if word not in _TITLES)
    text = f" {text} "
    return Counter(text[i:i + 3] for i in range(len(text) - 2))


def _similarity(a: Counter, b: Counter) -> float:
    norm = math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    return sum(v * b[g] for g, v in a.items()) / norm if norm else 0.0


def _learned(key: str, examples: list) -> tuple[str | None, float]:
    """Nearest neighbour over the names the user has already labelled."""
    grams = _grams(key)
    score, category = max(
        ((_similarity(grams, known), label) for known, label in examples),
        default=(0.0, None),
    )
    return (category, score) if score >= SIMILARITY_THRESHOLD else (None, score)


def categorize_transactions(
    transactions: pd.DataFrame,
    corrections: Mapping[str, str] | None = None,
) -> pd.DataFrame:
    required = {"description", "direction", "debit", "own_account_transfer"}
    missing = required - set(transactions.columns)
    if missing:
        raise ValueError(f"Transactions are missing required columns: {', '.join(sorted(missing))}")

    corrections = dict(corrections or {})
    examples = [(_grams(key), label) for key, label in corrections.items()]
    result = transactions.copy()
    rows = []
    for row in result.to_dict("records"):
        description = str(row["description"])
        direction = str(row["direction"]).casefold()
        key = payee_key(description) or f"source-row:{row.get('source_row')}"
        category, origin, confidence = None, None, 1.0
        if key in corrections:
            category, origin = corrections[key], "session correction"
        elif bool(row["own_account_transfer"]):
            category, origin = "Self Transfer", "clear rule"
        else:
            for pattern, label in _RULES:
                if pattern.search(description) and not (label == "Income" and direction != "credit"):
                    category, origin = label, "clear rule"
                    break
        if category is None and (category := match_merchant(description)):
            origin = "merchant match"
        if category is None:
            category, confidence = _learned(key, examples)
            origin = "learned from your edits"
        if category is None:
            category = "Income" if direction == "credit" else "Miscellaneous"
            origin, confidence = "default", None
        rows.append((category, origin, confidence))

    categories = [r[0] for r in rows]
    result["model_category"] = None
    result["suggested_category"] = categories
    result["category"] = categories
    result["category_origin"] = [r[1] for r in rows]
    result["needs_review_reason"] = None
    result["prediction_confidence"] = [r[2] for r in rows]
    result["needs_review"] = False
    result["own_account_transfer"] = [c == "Self Transfer" for c in categories]
    result["is_spending"] = [
        str(d).casefold() == "debit" and c not in NOT_SPENDING
        for d, c in zip(result["direction"], categories)
    ]
    return result
