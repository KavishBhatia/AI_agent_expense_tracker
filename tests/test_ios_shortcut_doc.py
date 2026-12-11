"""The Shortcut guide recommends the text format `<Amount> at <Merchant>`: check the parser really reads it."""
from pathlib import Path

import pytest

from expense_tracker_agent.offline_rules import parse_expense_text

DOC = (Path(__file__).resolve().parent.parent / "docs" / "ios-shortcut.md").read_text()


@pytest.mark.parametrize("text", [
    "9,18 € at Sanjha Punjab",
    "9,18 at Sanjha Punjab",
    "€9,18 at Sanjha Punjab",
    "9.18 EUR at Sanjha Punjab",
    "1.234,56 € at Sanjha Punjab",
])
def test_amount_at_merchant_gives_amount_and_merchant_for_an_unknown_shop(text):
    parsed = parse_expense_text(text, selected_date="2026-12-10")
    assert parsed is not None
    assert parsed.merchant == "Sanjha Punjab"
    assert parsed.amount in (9.18, 1234.56)


def test_guide_tells_to_put_the_word_at_between_amount_and_merchant():
    assert "Amount at Merchant" in DOC
    assert "`at`" in DOC or "word at" in DOC


def test_guide_shows_the_response_in_a_notification_and_explains_silence():
    assert "Show Notification** after it, showing **Contents of URL**" in DOC
    assert "no notification" in DOC.lower()


def test_guide_points_to_the_dashboard_panel_for_requests_that_never_arrive():
    assert "Apple Pay Shortcut requests by outcome" in DOC


def test_guide_says_the_wallet_automation_was_tested_with_real_payments():
    assert "still being tested" not in DOC
    assert "real Apple Pay payments" in DOC
    assert "Ask for Text" in DOC


def test_guide_explains_what_the_transaction_variable_gives():
    assert "Transaction" in DOC and "merchant name" in DOC
    assert "Get Dictionary Value" in DOC


def test_guide_suggests_a_notification_with_the_exact_text_sent():
    assert "Amount** + **Provided Input" in DOC
