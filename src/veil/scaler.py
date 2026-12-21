"""Format-preserving proportional currency and number scaling."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Matches Rp / Rp. / IDR / $ / USD followed by a formatted number
CURRENCY_RE = re.compile(
    r"(?P<prefix>(?:\b(?:Rp\.?|IDR|USD)\s*|\$\s*))(?P<number>\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?!\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedCurrency:
    prefix: str
    value: float
    thousands_sep: str
    decimal_sep: str
    decimals: int
    is_idr: bool


def parse_currency_number(prefix: str, num_str: str) -> ParsedCurrency:
    prefix_clean = prefix.strip().upper().rstrip(".")
    is_idr = prefix_clean in {"RP", "IDR"}

    has_dot = "." in num_str
    has_comma = "," in num_str

    thousands_sep = ""
    decimal_sep = ""
    decimals = 0

    if has_dot and has_comma:
        if num_str.rfind(",") > num_str.rfind("."):
            # Indonesian/EU: 1.250.000,50
            thousands_sep = "."
            decimal_sep = ","
            decimals = len(num_str.split(",")[-1])
            numeric_str = num_str.replace(".", "").replace(",", ".")
        else:
            # US: 1,250,000.50
            thousands_sep = ","
            decimal_sep = "."
            decimals = len(num_str.split(".")[-1])
            numeric_str = num_str.replace(",", "")
    elif has_dot:
        parts = num_str.split(".")
        if len(parts) > 2 or (is_idr and len(parts[-1]) == 3):
            # Indonesian thousands: 15.000 or 1.250.000
            thousands_sep = "."
            numeric_str = num_str.replace(".", "")
        else:
            # Decimal: 12.50
            decimal_sep = "."
            decimals = len(parts[-1])
            numeric_str = num_str
    elif has_comma:
        parts = num_str.split(",")
        if len(parts) > 2 or len(parts[-1]) == 3:
            # US thousands: 250,000 or 1,250,000
            thousands_sep = ","
            numeric_str = num_str.replace(",", "")
        else:
            # Comma decimal: 1500,50
            decimal_sep = ","
            decimals = len(parts[-1])
            numeric_str = num_str.replace(",", ".")
    else:
        numeric_str = num_str

    return ParsedCurrency(
        prefix=prefix,
        value=float(numeric_str),
        thousands_sep=thousands_sep,
        decimal_sep=decimal_sep,
        decimals=decimals,
        is_idr=is_idr,
    )


def format_currency_number(parsed: ParsedCurrency, new_value: float) -> str:
    if parsed.decimals > 0:
        formatted = f"{new_value:,.{parsed.decimals}f}"
        if parsed.thousands_sep == "." and parsed.decimal_sep == ",":
            formatted = formatted.replace(",", "_").replace(".", ",").replace("_", ".")
        elif not parsed.thousands_sep:
            formatted = formatted.replace(",", "")
            if parsed.decimal_sep == ",":
                formatted = formatted.replace(".", ",")
    else:
        rounded = int(round(new_value))
        formatted = f"{rounded:,}"
        if parsed.thousands_sep == ".":
            formatted = formatted.replace(",", ".")
        elif not parsed.thousands_sep:
            formatted = formatted.replace(",", "")
    return f"{parsed.prefix}{formatted}"


def scale_text_currencies(text: str, factor: float, inverse: bool = False) -> tuple[str, int]:
    """Scale or unscale currency-tagged numbers in free text while preserving formatting."""
    if not text or factor <= 0:
        return text, 0

    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        prefix = match.group("prefix")
        num_str = match.group("number")
        parsed = parse_currency_number(prefix, num_str)
        scaled = (parsed.value / factor) if inverse else (parsed.value * factor)
        count += 1
        return format_currency_number(parsed, scaled)

    result = CURRENCY_RE.sub(_replace, text)
    return result, count


def scale_numeric_cell(value: int | float, factor: float, inverse: bool = False) -> int | float:
    """Scale or unscale a numeric spreadsheet price cell."""
    if factor <= 0:
        return value
    raw = (float(value) / factor) if inverse else (float(value) * factor)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(round(raw))
    return round(raw, 2)
