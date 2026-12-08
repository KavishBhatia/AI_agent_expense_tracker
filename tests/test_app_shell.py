"""The navbar shell in app.py: the phone menu (hamburger) must open and close."""
from types import SimpleNamespace
from unittest.mock import patch

import dash
from dash import _callback


def _find(component, component_id):
    """Depth-first search for a component by id in a Dash layout."""
    if getattr(component, "id", None) == component_id:
        return component
    children = getattr(component, "children", None)
    if children is None:
        return None
    if not isinstance(children, (list, tuple)):
        children = [children]
    for child in children:
        found = _find(child, component_id)
        if found is not None:
            return found
    return None


def _trigger(triggered_id):
    return patch.object(dash, "callback_context", SimpleNamespace(triggered_id=triggered_id))


def test_navbar_has_a_toggler_and_a_collapse(real_app):
    assert _find(real_app.navbar, "navbar-toggler") is not None
    collapse = _find(real_app.navbar, "navbar-collapse")
    assert collapse is not None
    assert not getattr(collapse, "is_open", False)  # closed on a phone until the hamburger is tapped


def test_a_callback_drives_the_collapse(real_app):
    """Without a callback the hamburger does nothing (the bug)."""
    keys = list(_callback.GLOBAL_CALLBACK_MAP)
    assert any("navbar-collapse.is_open" in key for key in keys)


def test_tapping_the_hamburger_opens_the_menu(real_app):
    with _trigger("navbar-toggler"):
        assert real_app.toggle_navbar(1, "/", False) is True


def test_tapping_it_again_closes_the_menu(real_app):
    with _trigger("navbar-toggler"):
        assert real_app.toggle_navbar(2, "/", True) is False


def test_navigating_to_another_page_closes_the_menu(real_app):
    with _trigger("_pages_location"):
        assert real_app.toggle_navbar(2, "/history", True) is False


def test_the_tools_drawer_button_lives_in_the_collapsed_menu(real_app):
    """So the menu must be reachable on a phone for the drawer to be reachable."""
    collapse = _find(real_app.navbar, "navbar-collapse")
    assert _find(collapse, "tools-drawer-btn") is not None


# --- navbar colour: dbc adds `bg-primary` (an !important blue) that beats an inline teal ---------
import re as _re
from pathlib import Path as _Path

_CSS = (_Path(__file__).resolve().parents[1] / "assets" / "custom.css").read_text()


def test_navbar_carries_the_app_class(real_app):
    assert "app-navbar" in real_app.navbar.className


def test_teal_wins_over_bootstrap_blue_because_it_is_important(real_app):
    """An inline style cannot beat `.bg-primary { ... !important }`, so the teal lives in CSS."""
    rule = _re.search(r"\.app-navbar[^{]*\{([^}]*)\}", _CSS)
    assert rule, "no .app-navbar rule in custom.css"
    assert _re.search(r"background-color:\s*#0f766e\s*!important", rule.group(1))


def test_navbar_has_no_inline_background_that_would_mislead(real_app):
    assert "backgroundColor" not in (real_app.navbar.style or {})
