"""CSV reading helpers shared by the main CSV import and the trip CSV import."""
import io
import math
import re
from typing import Optional

import pandas as pd

# Currency symbols and words, also glued to digits ("12EUR").
_CURRENCY = re.compile(r"[€$£]|(?<![A-Za-z])(?:eur|euro|euros|usd|gbp)(?![A-Za-z])", re.IGNORECASE)
_NUMBER = re.compile(r"[+-]?[\d.,]+(?:[eE][+-]?\d+)?")


def decode_csv(raw: bytes) -> str:
    """Decode an uploaded CSV: UTF-8 (a BOM is dropped), then Windows-1252 (what German
    Excel writes, so '€' survives), then Latin-1, which accepts any byte."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def read_csv_bytes(raw: bytes, dtype: Optional[type] = None) -> pd.DataFrame:
    """Read an uploaded CSV into a DataFrame, detecting the delimiter (comma, semicolon,
    tab...). Raises if the file is empty or cannot be parsed."""
    text = decode_csv(raw)
    try:
        return pd.read_csv(io.StringIO(text), sep=None, engine="python", dtype=dtype)
    except Exception:
        # delimiter sniffing can fail on single-column files: try the plain comma reader
        return pd.read_csv(io.StringIO(text), dtype=dtype)


def parse_amount(raw) -> float:
    """Parse an amount cell such as '9,49', '€5.99', '1,234.50', '1.234,50' or '1 234,50'.

    With both separators the last one is the decimal point. A single separator is a decimal
    point unless it repeats ('1,234,567' is a million). That leaves one ambiguity, a lone
    separator followed by three digits ('1,234'), which is read as a decimal like before.
    Raises ValueError if the value is not a finite number.
    """
    if isinstance(raw, bool):
        raise ValueError("Not a number")
    if isinstance(raw, (int, float)):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError("Not a number")
        return value

    text = re.sub(r"\s+", "", _CURRENCY.sub("", str(raw)))
    if not _NUMBER.fullmatch(text):
        raise ValueError(f"Not a number: {raw!r}")

    commas, dots = text.count(","), text.count(".")
    if commas and dots:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        grouped = rf"[+-]?\d{{1,3}}(?:{re.escape(thousands)}\d{{3}})+{re.escape(decimal)}\d*(?:[eE][+-]?\d+)?"
        if not re.fullmatch(grouped, text):
            raise ValueError(f"Not a number: {raw!r}")
        text = text.replace(thousands, "").replace(decimal, ".")
    elif commas >= 2 or dots >= 2:
        separator = "," if commas else "."
        grouped = rf"[+-]?\d{{1,3}}(?:{re.escape(separator)}\d{{3}})+(?:[eE][+-]?\d+)?"
        if not re.fullmatch(grouped, text):
            raise ValueError(f"Not a number: {raw!r}")
        text = text.replace(separator, "")
    elif commas:
        text = text.replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"Not a number: {raw!r}") from None
    if not math.isfinite(value):
        raise ValueError(f"Not a number: {raw!r}")
    return value


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value):
    """Make a text cell safe to open in Excel/Sheets: a cell starting with = + - @ (or a tab or
    carriage return) is run as a formula there, so such text gets a leading quote. Numbers and
    None are returned unchanged (a negative amount must stay a number)."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value
