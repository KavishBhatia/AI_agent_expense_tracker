"""Trip detail on a phone: each expense row becomes a compact card, so edit and delete are reachable."""
import re
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from expense_tracker_agent import trip_db
from pages import trip_detail as td

CSS = (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()
CELLS = ("store", "amount", "desc", "date", "cat", "actions")


@pytest.fixture(autouse=True)
def temp_trips_db():
    with tempfile.TemporaryDirectory() as d:
        with patch.object(trip_db, "TRIP_DB_PATH", Path(d) / "trips.db"):
            trip_db.init_trip_db()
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


def media_block(css):
    blocks = []
    for m in re.finditer(r"@media[^{]*max-width[^{]*\{", css):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        blocks.append(css[m.end():i - 1])
    assert blocks
    return "\n".join(blocks)


def rules_in(block, selector):
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", block):
        if selector in [s.strip() for s in sel.split(",")]:
            out.append(body)
    return " ".join(out)


def content(with_expenses=True):
    tid = trip_db.create_trip("Rome")
    if with_expenses:
        trip_db.insert_trip_expense(tid, 38.5, "Trattoria", "Food & Dining", "dinner", "2026-11-10")
        trip_db.insert_trip_expense(tid, 12.0, "Metro", "Commute", None, "2026-11-11")
    children, _ = td.render_trip(f"?id={tid}")
    return children


def the_table(children):
    tables = [n for n in walk(children if not isinstance(children, list) else type("X", (), {"children": children, "to_plotly_json": lambda s: {}})())
              if type(n).__name__ == "Table"]
    assert tables
    return tables[-1]


class TestMarkup:
    def test_table_has_the_trip_class(self):
        assert "trip-table" in the_table(content()).className

    def test_every_cell_is_named_so_css_can_place_it(self):
        rows = [n for n in walk(the_table(content())) if type(n).__name__ == "Tr"]
        body = [r for r in rows if any(type(c).__name__ == "Td" for c in r.children)]
        assert len(body) == 2
        for r in body:
            classes = " ".join(c.className or "" for c in r.children)
            for name in CELLS:
                assert f"trip-{name}" in classes, name

    def test_the_same_controls_are_still_there_for_the_callbacks(self):
        ids = [getattr(n, "id", None) for n in walk(the_table(content()))]
        types = {i["type"] for i in ids if isinstance(i, dict)}
        assert {"edit-trip-expense", "del-trip-expense"} <= types

    def test_the_empty_state_row_is_marked_so_it_is_not_squeezed_into_a_grid_cell(self):
        rows = [n for n in walk(the_table(content(with_expenses=False))) if type(n).__name__ == "Tr"]
        empty = [r for r in rows if "No expenses yet" in str([getattr(c, "children", "") for c in r.children])]
        assert empty and "trip-empty" in (empty[0].className or "")


class TestPhoneCss:
    def test_header_row_is_hidden_on_phones(self):
        assert "display: none" in rules_in(media_block(CSS), ".trip-table thead")

    def test_each_row_is_a_grid_card_on_phones(self):
        body = rules_in(media_block(CSS), ".trip-table tr")
        assert "display: grid" in body and "grid-template-areas" in body

    def test_every_named_cell_is_placed_in_the_grid_areas(self):
        block = media_block(CSS)
        areas = rules_in(block, ".trip-table tr")
        for name in CELLS:
            assert f"grid-area: {name}" in rules_in(block, f".trip-table .trip-{name}"), name
            assert re.search(rf'"[^"]*\b{name}\b[^"]*"', areas), f"{name} not in grid-template-areas"

    def test_the_empty_row_is_a_plain_block(self):
        assert "display: block" in rules_in(media_block(CSS), ".trip-table tr.trip-empty")

    def test_edit_and_delete_are_big_enough_for_a_thumb(self):
        body = rules_in(media_block(CSS), ".trip-table .trip-actions .btn")
        size = re.search(r"font-size:\s*([\d.]+)rem", body)
        assert size and float(size.group(1)) >= 1.25
        assert re.search(r"min-width:\s*(4\d|[5-9]\d)px", body)
        assert "!important" in body          # the buttons carry inline padding/size that CSS must beat

    def test_the_card_is_one_solid_surface(self):
        block = media_block(CSS)
        assert "background-color: transparent" in rules_in(block, ".trip-table td")
        assert "background-color" in rules_in(block, ".trip-table tr")

    def test_laptop_layout_is_not_touched_by_the_grid_rules(self):
        outside = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^}]*\})*[^}]*\}", "", CSS)
        assert ".trip-table" not in outside
