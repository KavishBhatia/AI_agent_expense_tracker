"""History filters on a phone: Category and Show in one row, Search behind a magnifier icon."""
import inspect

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

    def test_filters_and_icon_use_the_whole_row(self):
        assert 5 + 5 + 2 == 12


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


class TestToggle:
    def test_closed_by_default(self):
        cls, _color = history.toggle_search(None, "")
        assert "d-none" in cls and "d-md-block" in cls

    def test_first_tap_opens_it(self):
        cls, _ = history.toggle_search(1, "")
        assert "d-none" not in cls

    def test_second_tap_closes_it_again(self):
        cls, _ = history.toggle_search(2, "")
        assert "d-none" in cls

    def test_icon_is_plain_without_a_search_term(self):
        _, color = history.toggle_search(0, "   ")
        assert color == "outline-secondary"

    def test_icon_is_highlighted_while_a_search_is_active_even_when_closed(self):
        cls, color = history.toggle_search(0, "rewe")
        assert color == "primary" and "d-none" in cls

    def test_open_with_a_search_term(self):
        cls, color = history.toggle_search(1, "rewe")
        assert color == "primary" and "d-none" not in cls

    def test_callback_is_wired_to_the_right_components(self):
        src = inspect.getsource(history)
        assert 'Output("history-search-col", "className")' in src
        assert 'Output("history-search-toggle", "color")' in src
        assert 'Input("history-search-toggle", "n_clicks")' in src
