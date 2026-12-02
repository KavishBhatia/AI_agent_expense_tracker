"""Rule-based expense understanding that needs no network (used when Gemini is down)."""
import re
from dataclasses import dataclass
from datetime import date as _date, timedelta
from typing import Optional

from expense_tracker_agent.categoriser import merchant_rule_names, rule_category
from expense_tracker_agent.db import known_merchant_names, normalize_merchant


@dataclass(frozen=True)
class ParsedExpense:
    amount: float
    description: str
    merchant: Optional[str]
    category: str
    date: str  # ISO YYYY-MM-DD


# ── Category inference ────────────────────────────────────────────────────────

# Whole-word keywords, checked in this order (first group with a hit wins).
_KEYWORDS: list[tuple[str, frozenset[str]]] = [
    ("Alcohol", frozenset({
        "beer", "bier", "wine", "wein", "spirits", "cocktail", "cocktails", "vodka", "gin",
        "whisky", "whiskey", "rum", "prosecco", "alcohol", "pub"})),
    ("Personal Care", frozenset({
        "shampoo", "conditioner", "skincare", "cosmetics", "makeup", "toiletries", "soap",
        "toothpaste", "deodorant", "lotion", "perfume", "razor", "haircut", "hairdresser",
        "barber"})),
    ("Groceries", frozenset({
        "groceries", "grocery", "supermarket", "supermarkt", "bakery", "bäckerei",
        "lebensmittel", "bread", "brot", "milk", "milch", "eggs", "vegetables", "fruit",
        "cheese"})),
    ("Food & Dining", frozenset({
        "restaurant", "cafe", "café", "kaffee", "coffee", "pizza", "burger", "kebab", "döner",
        "doner", "mcdonald", "mcdonalds", "mensa", "bistro", "bäcker", "imbiss", "diner",
        "sushi", "lunch", "dinner", "breakfast", "brunch", "takeaway", "snack", "latte",
        "cappuccino"})),
    ("Commute", frozenset({
        "uber", "taxi", "bus", "bahn", "train", "metro", "tram", "mvv", "hvv", "bvg", "fuel",
        "tanken", "petrol", "parking", "db", "flixbus"})),
    ("Entertainment", frozenset({
        "cinema", "kino", "movie", "movies", "concert", "theatre", "theater", "museum",
        "netflix", "spotify", "gaming", "steam", "game", "games", "festival"})),
    ("Pharmacy", frozenset({
        "pharmacy", "apotheke", "medicine", "medication", "pills", "prescription", "dentist",
        "doctor", "aspirin"})),
    ("Health & Fitness", frozenset({
        "gym", "fitness", "protein", "supplement", "supplements", "vitamin", "vitamins",
        "yoga", "sports"})),
    ("Clothing & Fashion", frozenset({
        "clothes", "clothing", "shirt", "tshirt", "dress", "jeans", "shoes", "shoe", "jacket",
        "trousers", "socks", "sweater", "hoodie", "coat", "fashion"})),
    ("Electronics", frozenset({
        "headphones", "cable", "charger", "laptop", "electronics", "gadget", "keyboard", "usb"})),
    ("Housing & Utilities", frozenset({
        "rent", "miete", "electricity", "strom", "gas", "internet", "wifi", "insurance",
        "versicherung", "heating"})),
    ("Travel", frozenset({"flight", "hotel", "hostel", "airbnb"})),
    ("Subscriptions", frozenset({"subscription", "abo"})),
    ("Education", frozenset({"course", "tuition", "textbook", "books", "kurs"})),
    ("Gifts", frozenset({"gift", "present", "geschenk"})),
]

_WORD = re.compile(r"[a-zäöüß0-9]+")


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def _keyword_category(tokens: set[str]) -> Optional[str]:
    for category, words in _KEYWORDS:
        if tokens & words:
            return category
    return None


def infer_category(description: str, merchant: Optional[str]) -> str:
    """Category from what was bought first, then from where (same policy as the agent prompt)."""
    category = _keyword_category(_tokens(description or ""))
    if category:
        return category
    if merchant:
        category = rule_category(merchant) or _keyword_category(_tokens(merchant))
        if category:
            return category
    return "Miscellaneous"


# ── Text parsing ──────────────────────────────────────────────────────────────

# Names that are also everyday words: only treated as a store at the start of the
# message followed by "for", or after "at"/"bei"/"@".
_AMBIGUOUS_STORES = {"action", "total", "hit", "shell", "penny", "bolt", "norma"}

_STORE_NAMES = sorted(set(known_merchant_names()) | set(merchant_rule_names()), key=len, reverse=True)

_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DAY_MONTH = re.compile(r"\b(?:on|am)\s+(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?(?!\d)", re.I)
_DATE_WORD = re.compile(r"\b(yesterday|gestern|today|heute)\b", re.I)

# A number, optionally with thousands separators: 5, 5.99, 5,99, 1.234,50, 1,234.50
_NUM = r"\d{1,3}(?:\.\d{3})+,\d{1,2}|\d{1,3}(?:,\d{3})+\.\d{1,2}|\d+(?:[.,]\d{1,2})?"
_CUR_BEFORE = re.compile(rf"(?:[€$£]|\beur(?:o|os)?\b)\s*({_NUM})(?!\d)", re.I)
_CUR_AFTER = re.compile(rf"(?<![\d.,])({_NUM})\s*(?:[€$£]|\beur(?:o|os)?\b)", re.I)
_THOUSANDS = re.compile(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+,\d{1,2}|\d{1,3}(?:,\d{3})+\.\d{1,2})(?!\d)")
_DECIMAL = re.compile(r"(?<![\d.,])(\d+[.,]\d{1,2})(?!\d)")
_INTEGER = re.compile(r"(?<![\d.,])(\d+)(?!\d)(?![.,]\d)")

_WORDCH = r"[A-Za-zÄÖÜäöüß]"
_AT_MERCHANT = re.compile(
    rf"(?:\b(?:at|from|bei)\b|@)\s*({_WORDCH}[\w&'’.-]*"
    rf"(?:\s+(?!(?:for|für|on|am)\b){_WORDCH}[\w&'’.-]*){{0,2}})",
    re.I,
)
_FOR_CLAUSE = re.compile(r"\b(?:for|für)\s+(.+)$", re.I)
_LEADING_FILLER = re.compile(
    r"^(?:spent|paid|bought|bezahlt|ausgegeben|gekauft|an|on|to|for|für|at|euro|eur|[€$£]|[:,;.\-]+)(?:\s+|$)",
    re.I,
)


def _remove(text: str, span: tuple[int, int]) -> str:
    return f"{text[:span[0]]} {text[span[1]:]}"


def _extract_date(text: str, today: _date) -> tuple[Optional[str], str]:
    """Return (iso_date_or_None, text_without_the_date_expression)."""
    m = _ISO_DATE.search(text)
    if m:
        try:
            iso = _date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            iso = None
        return iso, _remove(text, m.span())
    m = _DAY_MONTH.search(text)
    if m:
        day, month = int(m[1]), int(m[2])
        year = int(m[3]) if m[3] else today.year
        if year < 100:
            year += 2000
        try:
            iso = _date(year, month, day).isoformat()
        except ValueError:
            iso = None
        return iso, _remove(text, m.span())
    m = _DATE_WORD.search(text)
    if m:
        offset = 1 if m[1].lower() in ("yesterday", "gestern") else 0
        return (today - timedelta(days=offset)).isoformat(), _remove(text, m.span())
    return None, text


def _extract_amount(text: str) -> tuple[Optional[float], str]:
    """Return (amount_or_None, text_without_the_amount)."""
    candidates = [m for m in (_CUR_BEFORE.search(text), _CUR_AFTER.search(text)) if m]
    m = min(candidates, key=lambda x: x.start()) if candidates else None
    m = m or _THOUSANDS.search(text) or _DECIMAL.search(text) or _INTEGER.search(text)
    if not m:
        return None, text
    return _to_float(m.group(1)), _remove(text, m.span())


def _to_float(number: str) -> float:
    """'12,50' -> 12.5; '1.234,50' -> 1234.5; '1,234.50' -> 1234.5 (last separator is the decimal)."""
    if "." in number and "," in number:
        decimal = "." if number.rfind(".") > number.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        number = number.replace(thousands, "")
        return float(number.replace(decimal, "."))
    return float(number.replace(",", "."))


def _extract_merchant(text: str) -> tuple[Optional[str], str]:
    """Return (merchant_or_None, text_without_the_merchant_phrase)."""
    m = _AT_MERCHANT.search(text)
    if m:
        return m.group(1).strip(" ,.;:-"), _remove(text, m.span())

    lowered = text.lower()
    stripped = lowered.lstrip()
    lead = len(lowered) - len(stripped)
    for name in _STORE_NAMES:
        if stripped.startswith(name) and not re.match(r"\w", stripped[len(name):len(name) + 1] or " "):
            after = stripped[len(name):].lstrip()
            if name not in _AMBIGUOUS_STORES or re.match(r"(?:for|für)\b", after):
                end = lead + len(name)
                return text[lead:end], text[end:]

    for name in _STORE_NAMES:
        if name in _AMBIGUOUS_STORES:
            continue
        m = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I)
        if m:
            return m.group(0), _remove(text, m.span())
    return None, text


def _clean_description(text: str) -> str:
    text = " ".join(text.split())
    m = _FOR_CLAUSE.search(text)
    if m:
        text = m.group(1)
    previous = None
    while previous != text:
        previous = text
        text = _LEADING_FILLER.sub("", text).strip()
    return text.strip(" ,.;:-")


def parse_expense_text(
    text: str,
    selected_date: Optional[str] = None,
    today: Optional[_date] = None,
) -> Optional[ParsedExpense]:
    """Understand 'store / purpose / amount / date' from free text without any model.

    Returns None when no positive amount can be found.
    """
    today = today or _date.today()
    work = (text or "").strip()
    if not work:
        return None

    text_date, work = _extract_date(work, today)
    amount, work = _extract_amount(work)
    if amount is None or amount <= 0:
        return None

    raw_merchant, work = _extract_merchant(work)
    merchant = normalize_merchant(raw_merchant) if raw_merchant else None
    description = _clean_description(work) or merchant or "Expense"

    expense_date = (selected_date or "")[:10] or text_date or today.isoformat()
    return ParsedExpense(
        amount=amount,
        description=description,
        merchant=merchant,
        category=infer_category(description, merchant),
        date=expense_date,
    )
