import re
from collections.abc import Mapping

import pandas as pd
from rapidfuzz import fuzz, process

from .text_utils import clean_text, merchant_key, merchant_tokens
from .train import CATEGORIES, normalize_category


NEEDS_REVIEW = "Needs review"
CONFIDENCE_REVIEW_THRESHOLD = 0.6

_RULES = (
    (re.compile(r"\b(?:atm|cash withdrawal|cash wd)\b", re.I), "Cash Withdrawal"),
    (re.compile(r"\b(?:salary|payroll)\b", re.I), "Income"),
    (
        re.compile(
            r"\b(?:own\s+(?:account|a\s*/?\s*c)|self\s+transfer|"
            r"internal\s+transfer|between\s+own\s+accounts|"
            r"(?:transfer|trf)\s+(?:to|from)\s+(?:own|self))\b",
            re.I,
        ),
        "Self Transfer",
    ),
    (re.compile(r"\b(?:emi|loan repayment|loan payment)\b", re.I), "Rent & EMI"),
    (
        re.compile(r"\b(?:sip|mutual fund|systematic investment)\b", re.I),
        "Investments",
    ),
)
_PURPOSE_WORDS = re.compile(
    r"\b(?:bill|food|grocery|groceries|rent|emi|medicine|medical|"
    r"purchase|shopping|ticket|travel|recharge|subscription|fee|insurance)\b",
    re.I,
)
_UPI_PAYEE = re.compile(
    r"\b(?:upi|imps)\s*/\s*(?:dr|debit)\s*/\s*([^/]{3,48})(?:/|$)",
    re.I,
)
_UPI_P2A_PAYEE = re.compile(
    r"\bupi\s*/\s*p2a\s*/\s*[^/]{1,48}\s*/\s*([^/]{3,48})(?:/|$)",
    re.I,
)
_UPI_P2M_PAYEE = re.compile(
    r"\bupi\s*/\s*p2m\s*/\s*[^/]{1,48}\s*/\s*([^/]{3,48})(?:/|$)",
    re.I,
)
_PERSON_BUSINESS_TERMS = re.compile(
    r"\b(?:bank|company|corp|corporation|finance|financial|fund|"
    r"limited|ltd|merchant|mutual|pay|private|pvt|service|services|"
    r"solution|solutions|store|shop|trader|traders|trading)\b",
    re.I,
)
_MERCHANT_CATEGORIES = {
    "swiggy": "Food & Dining",
    "zomato": "Food & Dining",
    "dominos": "Food & Dining",
    "pizzahut": "Food & Dining",
    "burgerking": "Food & Dining",
    "haldiram": "Food & Dining",
    "mcdonalds": "Food & Dining",
    "kfc": "Food & Dining",
    "subway": "Food & Dining",
    "starbucks": "Food & Dining",
    "blinkit": "Groceries",
    "zepto": "Groceries",
    "bigbasket": "Groceries",
    "dmart": "Groceries",
    "jiomart": "Groceries",
    "amazon": "Shopping",
    "flipkart": "Shopping",
    "myntra": "Shopping",
    "meesho": "Shopping",
    "ajio": "Shopping",
    "nykaa": "Shopping",
    "snapdeal": "Shopping",
    "tatacliq": "Shopping",
    "uber": "Transport & Travel",
    "ola": "Transport & Travel",
    "rapido": "Transport & Travel",
    "irctc": "Transport & Travel",
    "redbus": "Transport & Travel",
    "abhibus": "Transport & Travel",
    "makemytrip": "Transport & Travel",
    "indigo": "Transport & Travel",
    "airtel": "Bills & Utilities",
    "jio": "Bills & Utilities",
    "bescom": "Bills & Utilities",
    "apollo": "Health",
    "pharmeasy": "Health",
    "netmeds": "Health",
    "cultfit": "Health",
    "netflix": "Entertainment",
    "spotify": "Entertainment",
    "hotstar": "Entertainment",
    "lic": "Insurance",
    "zerodha": "Investments",
}
_KEYWORD_CATEGORIES = (
    (
        re.compile(r"\bmetro\s+cash\s*(?:(?:&|and)\s*)?carry\b", re.I),
        "Shopping",
    ),
    (
        re.compile(
            r"\b(?:metro|railways?|rail\s+ticket|train\s+ticket|"
            r"local\s+train|suburban\s+rail|dmrc)\b",
            re.I,
        ),
        "Transport & Travel",
    ),
    (
        re.compile(
            r"\b(?:food|cafe|cafeteria|restaurant|diner|bakery|pizza|"
            r"burger|biryani|dhaba|tiffin|canteen|eatery|coffee|tea|juice)\b",
            re.I,
        ),
        "Food & Dining",
    ),
)
_MERCHANT_NAMES = tuple(
    merchant for merchant in _MERCHANT_CATEGORIES if len(merchant) >= 4
)


def payee_key(description: object) -> str:
    text = str(description)
    for pattern in (_UPI_PAYEE, _UPI_P2A_PAYEE, _UPI_P2M_PAYEE):
        match = pattern.search(text)
        if match is not None:
            payee_tokens = merchant_tokens(match.group(1))
            if payee_tokens:
                return " ".join(payee_tokens)
    return merchant_key(description)


def matches_payee_source(description: object, key: str) -> bool:
    if payee_key(description) == key:
        return True
    parts = key.split()
    if len(parts) < 2:
        return False
    pattern = r"\b" + r"[\s_-]+".join(re.escape(part) for part in parts) + r"\b"
    return bool(re.search(pattern, clean_text(description), re.I))


def _person_payment(description: object) -> bool:
    text = str(description)
    match = _UPI_PAYEE.search(text) or _UPI_P2A_PAYEE.search(text)
    if match is None or _PURPOSE_WORDS.search(text):
        return False
    payee = match.group(1).strip()
    if _PERSON_BUSINESS_TERMS.search(payee):
        return False
    name_parts = re.findall(r"[a-z]+", payee, re.I)
    return 2 <= len(name_parts) <= 3 and all(len(part) >= 2 for part in name_parts)


def _rule_category(description: object, direction: str) -> str | None:
    text = str(description)
    for pattern, category in _RULES:
        if pattern.search(text):
            if category == "Income" and direction != "credit":
                continue
            return category
    return None


def match_merchant(description: object) -> str | None:
    text = clean_text(description).replace("/", " ")
    for merchant, category in _MERCHANT_CATEGORIES.items():
        if re.search(rf"\b{re.escape(merchant)}\b", text):
            return category
    match = process.extractOne(
        text,
        _MERCHANT_NAMES,
        scorer=fuzz.partial_ratio,
        score_cutoff=97,
    )
    return None if match is None else _MERCHANT_CATEGORIES[match[0]]


def _keyword_category(description: object) -> str | None:
    text = str(description)
    for pattern, category in _KEYWORD_CATEGORIES:
        if pattern.search(text):
            return category
    return None


def categorize_transactions(
    transactions: pd.DataFrame,
    model,
    corrections: Mapping[str, str] | None = None,
) -> pd.DataFrame:
    required = {"description", "direction", "debit", "own_account_transfer"}
    missing = required - set(transactions.columns)
    if missing:
        raise ValueError(
            f"Transactions are missing required columns: {', '.join(sorted(missing))}"
        )

    corrected = corrections or {}
    result = transactions.copy()
    descriptions = result["description"].map(clean_text)
    predictions: list[str | None] = [None] * len(result)
    confidences: list[float | None] = [None] * len(result)
    fallback_positions = []
    payees = result["description"].map(payee_key).tolist()

    for position, (_, row) in enumerate(result.iterrows()):
        direction = str(row["direction"]).casefold()
        payee = payees[position]
        rule_category = (
            "Self Transfer"
            if bool(row["own_account_transfer"])
            else _rule_category(row["description"], direction)
        )
        if payee in corrected or rule_category is not None:
            continue
        if (
            match_merchant(row["description"]) is not None
            or _keyword_category(row["description"]) is not None
            or _person_payment(row["description"])
        ):
            continue
        fallback_positions.append(position)

    if fallback_positions:
        texts = descriptions.iloc[fallback_positions].to_numpy()
        raw_predictions = model.predict(texts)
        if len(raw_predictions) != len(fallback_positions):
            raise ValueError("Model returned an unexpected number of predictions.")
        for position, prediction in zip(fallback_positions, raw_predictions):
            predictions[position] = str(prediction)
        if hasattr(model, "predict_proba"):
            probabilities = model.predict_proba(texts)
            if hasattr(probabilities, "detach"):
                probabilities = probabilities.detach().cpu().numpy()
            probabilities = pd.DataFrame(probabilities).to_numpy()
            if probabilities.ndim != 2 or probabilities.shape[0] != len(fallback_positions):
                raise ValueError("Model returned invalid prediction probabilities.")
            for position, row_probabilities in zip(fallback_positions, probabilities):
                confidences[position] = float(row_probabilities.max())

    categories = []
    origins = []
    reasons = []
    confidence_values = []
    review_flags = []
    transfer_flags = []
    spending_flags = []
    suggested_categories = []

    for position, (_, row) in enumerate(result.iterrows()):
        description = row["description"]
        direction = str(row["direction"]).casefold()
        payee = payees[position]
        correction = corrected.get(payee)
        rule_category = (
            "Self Transfer"
            if bool(row["own_account_transfer"])
            else _rule_category(description, direction)
        )
        merchant_category = (
            None
            if correction is not None or rule_category is not None
            else match_merchant(description)
        )
        keyword_category = (
            None
            if correction is not None
            or rule_category is not None
            or merchant_category is not None
            else _keyword_category(description)
        )
        person_payment = _person_payment(description)
        person_category = "Miscellaneous" if person_payment else None
        model_category = (
            normalize_category(predictions[position])
            if predictions[position] is not None
            else None
        )
        suggested = (
            correction
            or rule_category
            or merchant_category
            or keyword_category
            or person_category
            or model_category
        )
        confidence = (
            1.0
            if correction is not None
            or rule_category is not None
            or merchant_category is not None
            or keyword_category is not None
            else confidences[position]
        )
        review_reason = None
        if correction is not None:
            category, origin = correction, "session correction"
        elif rule_category is not None:
            category, origin = rule_category, "clear rule"
        elif merchant_category is not None:
            category, origin = merchant_category, "merchant match"
        elif keyword_category is not None:
            category, origin = keyword_category, "narration hint"
        elif person_payment:
            category, origin = "Miscellaneous", "person-to-person fallback"
        elif confidence is None or confidence < CONFIDENCE_REVIEW_THRESHOLD:
            category, origin = NEEDS_REVIEW, "model"
            review_reason = "Low or unavailable model confidence"
        else:
            category, origin = suggested or NEEDS_REVIEW, "model"

        if category not in set(CATEGORIES) | {NEEDS_REVIEW}:
            category = NEEDS_REVIEW
            review_reason = "Prediction could not be mapped to a supported category"
        is_transfer = category == "Self Transfer"
        categories.append(category)
        origins.append(origin)
        reasons.append(review_reason)
        confidence_values.append(confidence)
        review_flags.append(category == NEEDS_REVIEW)
        transfer_flags.append(
            is_transfer
            if correction is not None
            else bool(row["own_account_transfer"]) or is_transfer
        )
        spending_flags.append(
            direction == "debit"
            and category not in {"Income", "Self Transfer"}
            and not is_transfer
        )
        suggested_categories.append(suggested or NEEDS_REVIEW)

    result["model_category"] = predictions
    result["suggested_category"] = suggested_categories
    result["category"] = categories
    result["category_origin"] = origins
    result["needs_review_reason"] = reasons
    result["prediction_confidence"] = confidence_values
    result["needs_review"] = review_flags
    result["own_account_transfer"] = transfer_flags
    result["is_spending"] = spending_flags
    return result
