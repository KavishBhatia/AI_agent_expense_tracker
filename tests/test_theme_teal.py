"""The whole app uses the teal accent: buttons, switches, focus rings, links, own chat bubbles."""
import re
from pathlib import Path

CSS = re.sub(r"/\*.*?\*/", "", (Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text(),
             flags=re.S)
TEAL, TEAL_DARK = "#0d9488", "#0f766e"
BOOTSTRAP_BLUE = ("#0d6efd", "13, 110, 253", "13,110,253", "#0b5ed7")


def rule(selector):
    out = []
    for sel, body in re.findall(r"([^{}@]+)\{([^}]*)\}", CSS):
        if selector in [s.strip() for s in sel.split(",")]:
            out.append(body)
    assert out, f"no rule for {selector}"
    return " ".join(out)


def has(body, prop, value):
    return re.search(rf"{re.escape(prop)}:\s*{re.escape(value)}\b", body) is not None


class TestVariables:
    def test_root_primary_is_teal(self):
        body = rule(":root")
        assert has(body, "--bs-primary", TEAL)
        assert has(body, "--bs-primary-rgb", "13, 148, 136")

    def test_links_follow_the_accent(self):
        body = rule(":root")
        assert has(body, "--bs-link-color", TEAL_DARK)
        assert has(body, "--bs-link-hover-color", "#115e59")


class TestButtons:
    def test_primary_button_colours(self):
        body = rule(".btn-primary")
        assert has(body, "--bs-btn-bg", TEAL)
        assert has(body, "--bs-btn-border-color", TEAL)
        assert has(body, "--bs-btn-hover-bg", TEAL_DARK)
        assert has(body, "--bs-btn-hover-border-color", TEAL_DARK)
        assert has(body, "--bs-btn-active-bg", "#115e59")
        assert has(body, "--bs-btn-disabled-bg", TEAL)

    def test_primary_button_keeps_white_text(self):
        assert has(rule(".btn-primary"), "--bs-btn-color", "#fff")

    def test_outline_primary_button_colours(self):
        body = rule(".btn-outline-primary")
        assert has(body, "--bs-btn-color", TEAL)
        assert has(body, "--bs-btn-border-color", TEAL)
        assert has(body, "--bs-btn-hover-bg", TEAL)

    def test_focus_ring_of_buttons_is_teal(self):
        assert "13, 148, 136" in rule(".btn-primary")


class TestFormControls:
    def test_checked_switches_and_checkboxes_are_teal(self):
        body = rule(".form-check-input:checked")
        assert has(body, "background-color", TEAL) and has(body, "border-color", TEAL)

    def test_focused_inputs_have_a_teal_ring(self):
        body = rule(".form-control:focus")
        assert has(body, "border-color", "#5eead4")      # light teal border, like Bootstrap's light blue
        assert "13, 148, 136" in body

    def test_focused_selects_too(self):
        assert has(rule(".form-select:focus"), "border-color", "#5eead4")

    def test_switch_knob_when_focused_is_not_bootstrap_blue(self):
        body = rule(".form-switch .form-check-input:focus")
        assert "%235eead4" in body.lower()      # light teal knob
        assert "0d6efd" not in body.lower() and "86b7fe" not in body.lower()


class TestNothingBlueLeft:
    def test_custom_css_does_not_use_the_bootstrap_blue(self):
        assert not any(b in CSS.lower() for b in ("#0d6efd", "13, 110, 253", "13,110,253"))

    def test_page_code_does_not_hardcode_the_bootstrap_blue(self):
        root = Path(__file__).resolve().parents[1]
        for path in [root / "app.py", *sorted((root / "pages").glob("*.py"))]:
            assert "0d6efd" not in path.read_text().lower(), path.name

    def test_own_chat_bubble_is_teal(self):
        from pages.add_expense import _bubble
        assert _bubble("hi", True).style["background"] == TEAL


class TestDashComponents:
    def test_dash_interactive_colour_is_teal_not_purple(self):
        """Sliders (handle and filled track) take their colour from this Dash variable."""
        body = rule(":root")
        assert has(body, "--Dash-Fill-Interactive-Strong", TEAL)
        assert "7f4bc4" not in CSS.lower()


class TestBudgetSliders:
    def test_every_budget_slider_has_the_slider_class(self):
        from pages import budgets
        sliders = [n for n in _walk(budgets._slider_rows(budgets._PRIMARY_CATEGORIES, {}))
                   if type(n).__name__ == "Slider"]
        assert len(sliders) == len(budgets._PRIMARY_CATEGORIES)
        assert all("budget-slider" in s.className for s in sliders)

    def test_room_above_the_slider_for_the_value_bubble(self):
        """The bubble pops up above the handle; without room it covers the category name."""
        body = rule(".budget-slider")
        m = re.search(r"margin-top:\s*(\d+)px", body)
        assert m and int(m.group(1)) >= 28


def _walk(nodes):
    stack = list(nodes) if isinstance(nodes, (list, tuple)) else [nodes]
    while stack:
        n = stack.pop(0)
        yield n
        ch = getattr(n, "children", None)
        if ch is None:
            continue
        stack.extend(ch if isinstance(ch, (list, tuple)) else [ch])
