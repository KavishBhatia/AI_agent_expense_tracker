"""Scan Receipt: the action buttons are hidden until a receipt is parsed, and use the app's teal."""
from pages import scan_receipt as scan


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
    return next(n for n in walk(scan.layout() if callable(scan.layout) else scan.layout)
                if getattr(n, "id", None) == component_id)


class TestActionsStayHiddenUntilAReceiptIsParsed:
    def test_the_container_starts_hidden(self):
        assert find("receipt-actions").style == {"display": "none"}

    def test_no_bootstrap_display_class_overrides_the_inline_display_none(self):
        # d-flex is `display: flex !important`, which beats the inline style and showed the buttons always
        classes = (find("receipt-actions").className or "").split()
        assert not [c for c in classes if c.startswith("d-") and not c.startswith("d-md")], classes

    def test_a_valid_receipt_shows_them_as_a_flex_row(self):
        assert scan.show_actions({"merchant": "x"}) == {"display": "flex"}

    def test_no_receipt_or_an_error_keeps_them_hidden(self):
        assert scan.show_actions(None) == {"display": "none"}
        assert scan.show_actions({"error": "x"}) == {"display": "none"}


class TestButtonsUseTheTealPrimary:
    def test_confirm_and_save(self):
        assert find("receipt-confirm-btn").color == "primary"

    def test_date_is_correct_save(self):
        assert find("receipt-date-confirm-btn").color == "primary"
