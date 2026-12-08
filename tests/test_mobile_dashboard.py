"""Dashboard on a phone: stacked filters, compact KPI row, shorter charts without the toolbar."""
import re
from pathlib import Path

from pages import dashboard

CSS = (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()
CHART_IDS = ["chart-trend", "chart-donut", "chart-weekly", "chart-merchants",
             "chart-sub-breakdown", "chart-heatmap", "chart-groceries-trend"]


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


def find(component_id):
    return next(n for n in walk(dashboard.layout) if getattr(n, "id", None) == component_id)


def column_of(component_id):
    last = None
    for n in walk(dashboard.layout):
        if type(n).__name__ == "Col" and any(getattr(c, "id", None) == component_id for c in walk(n)):
            last = n
    assert last is not None
    return last


def phone_css():
    blocks = []
    for m in re.finditer(r"@media[^{]*max-width[^{]*\{", CSS):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(CSS[i], 0)
            i += 1
        blocks.append(CSS[m.end():i - 1])
    return re.sub(r"/\*.*?\*/", "", "\n".join(blocks), flags=re.S)


def rule(block, selector):
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", block):
        if selector in [s.strip() for s in sel.split(",")]:
            out.append(body)
    return " ".join(out)


class TestFiltersStack:
    def test_period_dropdown_is_full_width_on_phones_and_auto_on_desktop(self):
        col = column_of("period-select")
        assert col.xs == 12 and col.md == "auto"

    def test_period_dropdown_has_no_inline_max_width(self):
        assert "maxWidth" not in (getattr(find("period-select"), "style", None) or {})

    def test_period_dropdown_keeps_its_200px_limit_on_desktop_via_css(self):
        assert re.search(r"@media\s*\(min-width:\s*768px\)\s*\{[^}]*\.dash-period\s*\{[^}]*max-width:\s*200px", CSS)

    def test_toggle_and_note_each_get_their_own_row_on_phones(self):
        assert column_of("dash-include-recurring").xs == 12
        note_col = next(n for n in walk(dashboard.layout) if type(n).__name__ == "Col"
                        and any("recurring costs are hidden" in str(getattr(c, "children", ""))
                                for c in walk(n)))
        assert note_col.xs == 12


class TestSpacing:
    def test_rows_above_the_cards_are_tighter_on_phones(self):
        rows = [n for n in dashboard.layout.children if type(n).__name__ == "Row"][:2]
        for r in rows:
            assert "mb-2" in r.className and "mb-md-4" in r.className


class TestKpiRow:
    def _cards(self):
        from expense_tracker_agent import db
        db.init_db()
        out = dashboard.update_dashboard("last_14_days", None, False)
        row = out[0] if isinstance(out, (list, tuple)) else out
        return row

    def test_three_cards_fit_in_one_row_on_phones(self):
        cols = self._cards()
        assert len(cols) == 3
        for col in cols:
            assert col.xs == 4 and col.md == 4

    def test_kpi_cards_have_the_compact_class(self):
        for col in self._cards():
            card = col.children
            assert "kpi-card" in card.className

    def test_phone_css_shrinks_the_kpi_numbers(self):
        body = rule(phone_css(), ".kpi-card h3")
        assert re.search(r"font-size:\s*1\.[0-3]\d*rem", body)


class TestCharts:
    def test_all_charts_carry_the_graph_class(self):
        for cid in CHART_IDS:
            assert "dash-graph" in (find(cid).className or ""), cid

    def test_phone_charts_are_shorter_than_plotlys_450px(self):
        body = rule(phone_css(), ".dash-graph")
        h = int(re.search(r"height:\s*(\d+)px", body).group(1))
        assert 240 <= h <= 360

    def test_toolbar_is_hidden_on_phones_only(self):
        assert "display: none" in rule(phone_css(), ".dash-graph .modebar-container")
        outside = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^}]*\})*[^}]*\}", "", CSS)
        assert ".modebar-container" not in outside


class TestLaptopLayoutUnchanged:
    def test_note_sits_beside_the_toggle_on_wide_screens(self):
        note_col = next(n for n in walk(dashboard.layout) if type(n).__name__ == "Col"
                        and any("recurring costs are hidden" in str(getattr(c, "children", ""))
                                for c in walk(n)))
        assert note_col.xs == 12 and note_col.md is True


class TestHeatmapKeepsItsHeight:
    def test_heatmap_is_taller_than_the_other_phone_charts(self):
        body = rule(phone_css(), "#chart-heatmap")
        h = int(re.search(r"height:\s*(\d+)px", body).group(1))
        assert h >= 400
