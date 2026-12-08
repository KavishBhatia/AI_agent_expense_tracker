"""History filters on a phone: Category and Show in one row, Search behind a magnifier icon.

The open/close logic runs in the browser (a clientside callback), so no keystroke makes a
server round trip. The JavaScript is exercised here with Node when it is installed.
"""
import ast
import inspect
import json
import shutil
import subprocess

import pytest

from pages import history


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


def root():
    return history.layout() if callable(history.layout) else history.layout


def col_of(component_id):
    last = None
    for n in walk(root()):
        if type(n).__name__ == "Col" and any(getattr(c, "id", None) == component_id for c in walk(n)):
            last = n
    assert last is not None, component_id
    return last


def find(component_id):
    return next(n for n in walk(root()) if getattr(n, "id", None) == component_id)


class TestOneRow:
    def test_category_and_show_share_a_row_on_phones(self):
        for cid in ("history-filter-cat", "history-filter-kind"):
            col = col_of(cid)
            assert col.xs == 5 and col.md == 3, cid

    def test_the_search_icon_fits_in_the_same_row(self):
        assert col_of("history-search-toggle").xs == 2

    def test_the_three_columns_add_up_to_exactly_one_row(self):
        widths = [col_of(cid).xs for cid in ("history-filter-cat", "history-filter-kind", "history-search-toggle")]
        assert sum(widths) == 12


class TestSearchIcon:
    def test_icon_button_is_a_magnifier_with_an_accessible_name(self):
        btn = find("history-search-toggle")
        text = " ".join(str(getattr(n, "children", "")) for n in walk(btn))
        assert "🔍" in text
        assert "Search" in text                       # read by screen readers (visually hidden)

    def test_icon_is_only_shown_on_phones(self):
        assert "d-md-none" in col_of("history-search-toggle").className

    def test_search_box_is_hidden_on_phones_but_always_visible_on_desktop(self):
        cls = find("history-search-col").className
        assert "d-none" in cls and "d-md-block" in cls

    def test_search_input_still_exists_with_the_same_id(self):
        assert find("history-search").placeholder

    def test_screen_readers_are_told_what_the_icon_controls_and_that_it_starts_closed(self):
        btn = find("history-search-toggle")
        props = btn.to_plotly_json()["props"]
        assert props["aria-controls"] == "history-search-col"
        assert props["aria-expanded"] == "false"


class TestWiring:
    def _call(self):
        tree = ast.parse(inspect.getsource(history))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "clientside_callback"
                 and ast.unparse(n.args[0]) == "SEARCH_JS"]
        assert len(calls) == 1, "SEARCH_JS must be registered as one clientside callback"
        return " ".join(ast.unparse(a) for a in calls[0].args).replace('"', "'")

    def test_outputs(self):
        text = self._call()
        for out in ("Output('history-search-col', 'className')",
                    "Output('history-search-toggle', 'className')",
                    "Output('history-search-toggle', 'aria-expanded')"):
            assert out in text, out

    def test_inputs(self):
        text = self._call()
        assert "Input('history-search-toggle', 'n_clicks')" in text
        assert "Input('history-search', 'value')" in text

    def test_there_is_no_server_side_callback_for_it_any_more(self):
        assert not hasattr(history, "toggle_search")


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
class TestSearchJs:
    HARNESS = """
const calls = [];
let trigger = process.argv[1];
global.window = {dash_clientside: {callback_context: {triggered_id: trigger}}};
global.document = {getElementById: (id) => ({focus: () => calls.push('focus:' + id)})};
global.setTimeout = (fn) => fn();
const f = (%s);
const out = f(JSON.parse(process.argv[2]), JSON.parse(process.argv[3]));
console.log(JSON.stringify({out, calls}));
"""

    def run(self, n_clicks, value, trigger="history-search-toggle"):
        script = self.HARNESS % history.SEARCH_JS
        res = subprocess.run([NODE, "-e", script, trigger, json.dumps(n_clicks), json.dumps(value)],
                             capture_output=True, text=True, check=True)
        data = json.loads(res.stdout)
        cls, button, expanded = data["out"]
        return cls, button, expanded, data["calls"]

    def test_closed_by_default(self):
        cls, color, expanded, _ = self.run(0, "", trigger="")
        assert "d-none" in cls and "d-md-block" in cls
        assert "btn-outline-secondary" in color and expanded == "false"

    def test_first_tap_opens_it_and_puts_the_cursor_in_the_field(self):
        cls, _, expanded, calls = self.run(1, "")
        assert "d-none" not in cls and expanded == "true"
        assert calls == ["focus:history-search"]

    def test_second_tap_closes_it_without_focusing(self):
        cls, _, expanded, calls = self.run(2, "")
        assert "d-none" in cls and expanded == "false" and calls == []

    def test_a_search_term_keeps_the_box_visible_so_you_can_see_and_clear_it(self):
        cls, color, expanded, _ = self.run(0, "rewe", trigger="history-search")
        assert "d-none" not in cls and "btn-primary" in color and expanded == "true"

    def test_typing_never_steals_focus(self):
        _, _, _, calls = self.run(1, "rew", trigger="history-search")
        assert calls == []

    def test_a_blank_term_counts_as_no_search(self):
        cls, color, _, _ = self.run(0, "   ", trigger="history-search")
        assert "d-none" in cls and "btn-outline-secondary" in color

    def test_clearing_the_term_closes_a_box_that_was_only_open_because_of_it(self):
        cls, color, _, _ = self.run(0, "", trigger="history-search")
        assert "d-none" in cls and "btn-outline-secondary" in color
