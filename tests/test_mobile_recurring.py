"""Recurring on a phone: each table row becomes a compact card, so the actions are reachable."""
import re
from pathlib import Path

import pytest

from expense_tracker_agent import db
from expense_tracker_agent import recurring as rec
from pages import recurring

CSS = (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()
CELLS = ("desc", "cat", "freq", "amount", "monthly", "next", "status", "actions")


@pytest.fixture(autouse=True)
def two_items():
    with db._conn() as conn:
        conn.execute("DELETE FROM recurring_expenses")
    rec.create_recurring(800.0, "Housing & Utilities", "Rent", "Landlord", "monthly", "2026-01-01")
    rec.create_recurring(120.0, "Health & Fitness", "Gym", None, "yearly", "2026-03-01")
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


class TestMarkup:
    def test_table_has_the_recurring_class(self):
        assert "rec-table" in recurring.render_table().className

    def test_every_cell_is_named_so_css_can_place_it(self):
        rows = [n for n in walk(recurring.render_table()) if type(n).__name__ == "Tr"]
        body = [r for r in rows if any(type(c).__name__ == "Td" for c in r.children)]
        assert len(body) == 2
        for r in body:
            classes = " ".join(c.className or "" for c in r.children)
            for name in CELLS:
                assert f"rec-{name}" in classes, name

    def test_the_same_controls_are_still_there_for_the_callbacks(self):
        ids = [getattr(n, "id", None) for n in walk(recurring.render_table())]
        types = {i["type"] for i in ids if isinstance(i, dict)}
        assert {"rec-edit", "rec-toggle", "rec-delete"} <= types


class TestPhoneCss:
    def test_header_row_is_hidden_on_phones(self):
        assert "display: none" in rules_in(media_block(CSS), ".rec-table thead")

    def test_each_row_is_a_grid_card_on_phones(self):
        body = rules_in(media_block(CSS), ".rec-table tr")
        assert "display: grid" in body and "grid-template-areas" in body

    def test_every_named_cell_is_placed_in_the_grid_areas(self):
        block = media_block(CSS)
        areas = rules_in(block, ".rec-table tr")
        for name in CELLS:
            assert f"grid-area: {name}" in rules_in(block, f".rec-table .rec-{name}"), name
            assert re.search(rf'"[^"]*\b{name}\b[^"]*"', areas), f"{name} not in grid-template-areas"

    def test_buttons_are_big_enough_for_a_thumb(self):
        body = rules_in(media_block(CSS), ".rec-table .rec-actions .btn")
        assert re.search(r"min-height:\s*(4\d|[5-9]\d)px", body)

    def test_the_card_labels_the_two_bare_numbers(self):
        block = media_block(CSS)
        assert "per month" in rules_in(block, ".rec-table .rec-monthly::after")
        assert "Next due" in rules_in(block, ".rec-table .rec-next::before")

    def test_the_card_is_one_solid_surface_not_white_strips_on_a_tinted_row(self):
        block = media_block(CSS)
        assert "background-color: transparent" in rules_in(block, ".rec-table td") or \
            "background: transparent" in rules_in(block, ".rec-table td")
        assert "background" in rules_in(block, ".rec-table tr")

    def test_laptop_layout_is_not_touched_by_the_grid_rules(self):
        outside = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^}]*\})*[^}]*\}", "", CSS)
        assert ".rec-table" not in outside
