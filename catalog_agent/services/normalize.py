"""Text normalisation shared by the keyword lane and exact matching.

Every rule here exists because of a concrete row in data/products.json or a
query in eval/queries.json (see tests/test_normalize.py).
"""

from __future__ import annotations

import re
import unicodedata

# Hyphen look-alikes: en dash, em dash, minus sign, non-breaking hyphen, ...
# P-0024's code 'MCB–63A–C' uses en dashes.
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")

# '6.0mm' -> '6mm' so it meets the query '6mm' (P-0022 'Armoured Cable 6.0mm').
_TRAILING_ZERO = re.compile(r"(\d+)\.0+(?!\d)")

_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?[a-z]*")

# Words that carry no product meaning but appear in queries and descriptions.
STOPWORDS = frozenset(
    "a an and the for with of to in on by or at from is are can need want".split()
)


def norm_text(text: str) -> str:
    """Lower-case, unify dashes, collapse whitespace, drop '.0' decimals."""
    text = unicodedata.normalize("NFKC", text or "").translate(_DASHES).lower()
    text = _TRAILING_ZERO.sub(r"\1", text)
    return " ".join(text.split())


def tokens(text: str) -> list[str]:
    """Meaningful tokens: '2.5mm' stays one token, stopwords dropped."""
    return [t for t in _TOKEN.findall(norm_text(text)) if t not in STOPWORDS]


def compact(text: str) -> str:
    """Letters and digits only: 'WD-40/400ML' -> 'wd40400ml', 'CBL-PVC-25 ' -> 'cblpvc25'."""
    return re.sub(r"[^a-z0-9]", "", norm_text(text))
