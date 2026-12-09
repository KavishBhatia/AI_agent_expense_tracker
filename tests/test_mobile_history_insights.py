"""History's Category Insights on a phone: compact cards like the Dashboard's KPI row."""
import re
from pathlib import Path

import pytest

from expense_tracker_agent import db
from pages import history

CSS = (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()


@pytest.fixture(autouse=True)
def some_expenses():
    with db._conn() as conn:
        conn.execute("DELETE FROM expenses")
    db.insert_expense(4.8, "Groceries", "Milk", "Edeka", "2026-12-01")
    db.insert_expense(12.0, "Groceries", "Cleaning", "dm", "2026-12-02")
    yield


def walk(node):
    yield node
    children = getattr(node, "children", None)
    if children is None:
        return
    if not isinstance(children, (list, tuple)):
        children = [children]
    for child in children:
        if hasattr(child, "to_plotly_json"):
            yield from walk(child)


def cols():
    row = history.update_stat_cards("Groceries", None, None, None)
    return [c for c in row.children if type(c).__name__ == "Col"]


def media_block(css):
    blocks = []
    for m in re.finditer(r"@media[^{]*max-width[^{]*\{", css):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        blocks.append(css[m.end():i - 1])
    return "\n".join(blocks)


def rules_in(block, selector):
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", block):
        if selector in [s.strip() for s in sel.split(",")]:
            out.append(body)
    return " ".join(out)


class TestLayout:
    def test_there_are_still_three_cards(self):
        assert len(cols()) == 3

    def test_averages_sit_side_by_side_on_a_phone_and_last_purchase_gets_its_own_row(self):
        a, b, last = cols()
        assert (a.xs, b.xs, last.xs) == (6, 6, 12)

    def test_on_a_laptop_all_three_stay_in_one_row(self):
        assert [c.md for c in cols()] == [4, 4, 4]

    def test_cards_carry_the_dashboard_compact_class(self):
        for col in cols():
            card = next(n for n in walk(col) if type(n).__name__ == "Card")
            assert "kpi-card" in (card.className or "")

    def test_the_rows_have_a_vertical_gap_so_stacked_cards_do_not_touch(self):
        row = history.update_stat_cards("Groceries", None, None, None)
        assert "gy-2" in (row.className or "")

    def test_without_a_category_the_hint_is_unchanged(self):
        out = history.update_stat_cards("", None, None, None)
        assert "Select a specific category" in str(out.children)


class TestCompactCss:
    def test_the_value_font_is_smaller_on_a_phone_for_the_history_h4_too(self):
        body = rules_in(media_block(CSS), ".kpi-card h4")
        assert re.search(r"font-size:\s*1\.\d+rem", body)

    def test_the_dashboard_rules_are_still_there(self):
        block = media_block(CSS)
        assert "font-size" in rules_in(block, ".kpi-card h3")
        assert "padding" in rules_in(block, ".kpi-card .card-body")
