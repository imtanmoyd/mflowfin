import re
import unicodedata


_LONG_NUMBER = re.compile(r"(?<!\w)\d{4,}(?!\w)")
_WHITESPACE = re.compile(r"\s+")
_MERCHANT_TOKEN = re.compile(r"[a-z0-9]+")
_GENERIC_TRANSACTION_WORDS = {
    "cr",
    "credit",
    "debit",
    "dr",
    "at",
    "card",
    "for",
    "from",
    "imps",
    "on",
    "online",
    "order",
    "neft",
    "payment",
    "pos",
    "purchase",
    "ref",
    "reference",
    "rtgs",
    "to",
    "transfer",
    "trf",
    "txn",
    "transaction",
    "upi",
    "via",
}


def clean_text(value: object) -> str:
    """Normalize narration text and remove long numeric references."""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    text = _LONG_NUMBER.sub(" ", text)
    return _WHITESPACE.sub(" ", text).strip()


def merchant_tokens(value: object) -> list[str]:
    text = clean_text(value)
    return [
        token
        for token in _MERCHANT_TOKEN.findall(text)
        if token not in _GENERIC_TRANSACTION_WORDS
    ]


def merchant_key(value: object) -> str:
    """Group by a merchant's first stable narration token, not transaction details."""
    tokens = merchant_tokens(value)
    return tokens[0] if tokens else ""
