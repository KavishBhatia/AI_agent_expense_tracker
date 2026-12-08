"""History on a phone: each table row becomes a compact card, so nothing needs side-scrolling."""
import re
from pathlib import Path

import pytest

from expense_tracker_agent import db
from pages import history

CSS = (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()


@pytest.fixture(autouse=True)
def one_expense():
    with db._conn() as conn:
        conn.execute("DELETE FROM expenses")
    db.insert_expense(4.8, "Groceries", "Milk and bread", "Edeka", "2026-12-01")
    db.insert_expense(12.0, "Groceries", "Cleaning stuff", "dm", "2026-12-02", source="recurring")
    yield


def table():
    _count, tbl, *_ = history.update_table("Groceries", "", None, None, None, 1, "all")
    return tbl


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


def media_block(css):
    """Everything inside the phone (max-width) media queries, joined."""
    blocks = []
    for m in re.finditer(r"@media[^{]*max-width[^{]*\{", css):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        blocks.append(css[m.end():i - 1])
    assert blocks, "no phone media query"
    return "\n".join(blocks)


def rules_in(block, selector):
    """All declaration bodies of rules whose selector list contains `selector`."""
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", block):
        if selector in [s.strip() for s in sel.split(",")]:
            out.append(body)
    return " ".join(out)


class TestRowMarkup:
    def test_table_has_the_history_class(self):
        assert "hist-table" in table().className

    def test_every_cell_is_named_so_css_can_place_it(self):
        rows = [n for n in walk(table()) if type(n).__name__ == "Tr"]
        body_rows = [r for r in rows if any(type(c).__name__ == "Td" for c in r.children)]
        assert len(body_rows) == 2
        for r in body_rows:
            classes = [c.className for c in r.children]
            for name in ("hist-date", "hist-store", "hist-cat", "hist-amount", "hist-desc", "hist-actions"):
                assert any(name in (c or "") for c in classes), name

    def test_the_same_controls_are_still_there_for_the_callbacks(self):
        ids = [getattr(n, "id", None) for n in walk(table())]
        types = {i["type"] for i in ids if isinstance(i, dict)}
        assert {"hist-cat-select", "edit-expense", "del-expense"} <= types


class TestPhoneCss:
    def test_header_row_is_hidden_on_phones(self):
        assert "display: none" in rules_in(media_block(CSS), ".hist-table thead")

    def test_each_row_is_a_grid_card_on_phones(self):
        body = rules_in(media_block(CSS), ".hist-table tr")
        assert "display: grid" in body
        assert "grid-template-areas" in body

    def test_every_named_cell_is_placed_in_the_grid(self):
        block = media_block(CSS)
        for name in ("date", "store", "cat", "amount", "desc", "actions"):
            assert f"grid-area: {name}" in rules_in(block, f".hist-table .hist-{name}"), name

    def test_category_dropdown_uses_the_card_width_not_a_fixed_150px(self):
        select_rule = rules_in(media_block(CSS), ".hist-table .hist-cat select")
        assert re.search(r"width:\s*100%", select_rule)
        assert re.search(r"min-width:\s*0", select_rule)

    def test_laptop_layout_is_not_touched_by_the_grid_rules(self):
        outside = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^}]*\})*[^}]*\}", "", CSS)
        assert "grid-template-areas" not in outside


class TestCardPolish:
    def test_action_column_has_a_fixed_width_so_dropdowns_line_up_across_cards(self):
        body = rules_in(media_block(CSS), ".hist-table tr")
        cols = re.search(r"grid-template-columns:\s*([^;]*);", body).group(1)
        assert "auto" not in cols and "1fr" in cols

    def test_edit_and_delete_buttons_are_big_enough_for_a_thumb(self):
        body = rules_in(media_block(CSS), ".hist-table .hist-actions .btn")
        size = re.search(r"font-size:\s*([\d.]+)rem", body)
        assert size and float(size.group(1)) >= 1.25
        assert re.search(r"min-width:\s*(4\d|[5-9]\d)px", body)   # at least ~40px wide
