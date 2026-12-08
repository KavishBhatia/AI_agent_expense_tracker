"""Add Expense on a phone: the message box must be reachable without scrolling past a huge chat box."""
import re
from pathlib import Path

from pages.add_expense import layout

CSS = (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()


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


def find(node, component_id):
    return next(n for n in walk(node) if getattr(n, "id", None) == component_id)


def column_containing(root, component_id):
    last = None
    for n in walk(root):
        if type(n).__name__ == "Col" and any(getattr(c, "id", None) == component_id for c in walk(n)):
            last = n
    assert last is not None, f"no column holds {component_id!r}"
    return last  # innermost column that holds it


def media_block(css, query_fragment):
    m = re.search(r"@media[^{]*" + re.escape(query_fragment) + r"[^{]*\{", css)
    assert m, f"no media query containing {query_fragment!r}"
    depth, i = 1, m.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(css[i], 0)
        i += 1
    return css[m.end():i - 1]


class TestChatBoxSize:
    def test_chat_box_has_no_fixed_inline_height(self):
        box = find(layout(), "chat-history")
        assert "chat-history" in (box.className or "")
        assert "height" not in (getattr(box, "style", None) or {})

    def test_desktop_height_is_kept(self):
        rule = re.search(r"\.chat-history\s*\{([^}]*)\}", CSS).group(1)
        assert "height: 380px" in rule
        assert "overflow-y: auto" in rule

    def test_phone_height_follows_the_screen_not_a_fixed_380px(self):
        block = media_block(CSS, "max-width")
        rule = re.search(r"\.chat-history\s*\{([^}]*)\}", block).group(1)
        assert re.search(r"height:\s*[^;]*(dvh|vh)", rule)
        assert "380px" not in rule


class TestMessageComesFirstOnPhones:
    def test_message_column_comes_before_the_date_column_in_the_page_itself(self):
        """Same order for the eye, the tab key and screen readers."""
        order = [getattr(n, "id", None) for n in walk(layout())]
        assert order.index("chat-input") < order.index("expense-date-picker")

    def test_on_desktop_the_date_is_still_drawn_left_of_the_message(self):
        root = layout()
        message_col = column_containing(root, "chat-input")
        date_col = column_containing(root, "expense-date-picker")
        assert "order-md-2" in message_col.className and "order-md-1" in date_col.className
        assert "order-1" not in message_col.className.replace("order-md-1", "")  # no phone-only reordering

    def test_message_and_date_keep_their_desktop_widths(self):
        root = layout()
        assert column_containing(root, "chat-input").md == 8
        assert column_containing(root, "expense-date-picker").md == 4


class TestPhoneFormFields:
    def test_inputs_use_16px_text_on_phones_so_ios_does_not_zoom(self):
        block = media_block(CSS, "max-width")
        assert re.search(r"input[^{]*\{[^}]*font-size:\s*16px", block)


class TestChatScrollsToTheNewestMessage:
    """With a shorter chat box, a new reply must not hide below the visible part."""

    def test_layout_has_a_sink_for_the_scroll_callback(self):
        assert find(layout(), "chat-scroll-sink") is not None

    def test_a_clientside_callback_watches_the_chat_history(self):
        """Read from the source: Dash's global callback map is reset by other tests."""
        import ast
        import inspect
        from pages import add_expense
        tree = ast.parse(inspect.getsource(add_expense))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "clientside_callback"]
        assert len(calls) >= 1
        text = " ".join(ast.unparse(a) for a in calls[0].args).replace('"', "'")
        assert "SCROLL_JS" in text
        assert "Output('chat-scroll-sink', 'data')" in text
        assert "Input('chat-history', 'children')" in text

    def test_scroll_script_scrolls_the_chat_box_to_the_bottom(self):
        from pages import add_expense
        assert "scrollHeight" in add_expense.SCROLL_JS and "chat-history" in add_expense.SCROLL_JS


class TestScrollKeepsYourPlace:
    def test_script_only_follows_the_bottom_when_you_were_there_or_just_sent_something(self):
        from pages import add_expense
        js = add_expense.SCROLL_JS
        assert "addEventListener('scroll'" in js      # remembers whether you scrolled up
        assert "typing-indicator" in js               # a message you just sent always scrolls


class TestRecentExpensesOnPageLoad:
    def setup_method(self):
        from expense_tracker_agent import db
        with db._conn() as conn:
            conn.execute("DELETE FROM expenses")

    def _text(self, node):
        parts = []
        for n in walk(node):
            ch = getattr(n, "children", None)
            if isinstance(ch, str):
                parts.append(ch)
        return " ".join(parts)

    def test_recent_list_is_filled_when_the_page_opens(self):
        from expense_tracker_agent import db
        db.insert_expense(4.8, "Groceries", "Milk", "Edeka", "2026-12-01")
        text = self._text(find(layout(), "recent-expenses-list"))
        assert "Milk" in text and "4.80" in text

    def test_recent_list_says_so_when_there_are_no_expenses(self):
        assert "No expenses yet" in self._text(find(layout(), "recent-expenses-list"))

    def test_page_load_list_and_reply_list_show_the_same_thing(self):
        from expense_tracker_agent import db
        from pages import add_expense
        db.insert_expense(4.8, "Groceries", "Milk", "Edeka", "2026-12-01")
        assert repr(add_expense._recent_list()) == repr(find(layout(), "recent-expenses-list").children)


class TestSpacingOnPhones:
    def test_recent_expenses_column_has_space_above_it_on_phones_only(self):
        root = layout()
        col = column_containing(root, "recent-expenses-list")
        assert "mt-4" in col.className and "mt-md-0" in col.className
