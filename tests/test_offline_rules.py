# tests/test_offline_rules.py
import unittest
from datetime import date

from expense_tracker_agent.offline_rules import ParsedExpense, infer_category, parse_expense_text
from expense_tracker_agent.tools import CATEGORIES

TODAY = date(2026, 6, 17)


def parse(text, selected_date=None):
    return parse_expense_text(text, selected_date=selected_date, today=TODAY)


class TestInferCategory(unittest.TestCase):
    def test_keyword_groups_from_the_description(self):
        cases = {
            "pizza night": "Food & Dining",
            "business lunch": "Food & Dining",
            "taxi home": "Commute",
            "train ticket": "Commute",
            "cinema tickets": "Entertainment",
            "shampoo": "Personal Care",
            "red wine": "Alcohol",
            "pink night dress": "Clothing & Fashion",
            "aspirin": "Pharmacy",
            "protein powder": "Health & Fitness",
            "electricity": "Housing & Utilities",
            "usb charger": "Electronics",
            "birthday gift": "Gifts",
            "hotel": "Travel",
            "milk and bread": "Groceries",
        }
        for description, category in cases.items():
            self.assertEqual(infer_category(description, None), category, description)

    def test_unknown_description_is_miscellaneous(self):
        self.assertEqual(infer_category("something unrecognisable", None), "Miscellaneous")

    def test_empty_inputs_are_miscellaneous(self):
        self.assertEqual(infer_category("", None), "Miscellaneous")
        self.assertEqual(infer_category("", ""), "Miscellaneous")

    def test_matches_whole_words_not_substrings(self):
        # these used to be Commute ("bus"), Alcohol ("bar", "gin"), Personal Care ("dm")
        self.assertNotEqual(infer_category("business trip", None), "Commute")
        self.assertEqual(infer_category("barcelona trip", None), "Miscellaneous")
        self.assertNotEqual(infer_category("begin course", None), "Alcohol")
        self.assertNotEqual(infer_category("admiral", None), "Personal Care")

    def test_is_case_insensitive(self):
        self.assertEqual(infer_category("BEER", None), "Alcohol")
        self.assertEqual(infer_category("", "EDEKA"), "Groceries")

    def test_description_decides_before_the_merchant(self):
        # what was bought matters, not where (same policy as the agent instruction)
        self.assertEqual(infer_category("beer", "Edeka"), "Alcohol")
        self.assertEqual(infer_category("shampoo", "Rewe"), "Personal Care")
        self.assertEqual(infer_category("pink dress", "Aldi"), "Clothing & Fashion")

    def test_merchant_rule_used_when_description_has_no_keyword(self):
        self.assertEqual(infer_category("weekly shop", "Edeka"), "Groceries")
        self.assertEqual(infer_category("stuff", "dm"), "Personal Care")
        self.assertEqual(infer_category("ride", "Uber Berlin"), "Commute")

    def test_merchant_keywords_used_as_last_resort(self):
        self.assertEqual(infer_category("", "Pizza Palace"), "Food & Dining")

    def test_always_returns_a_valid_category(self):
        for d, m in (("beer", None), ("", "Edeka"), ("zzz", "qqq"), ("gift", "Amazon")):
            self.assertIn(infer_category(d, m), CATEGORIES)

    def test_alcohol_has_priority_over_other_groups(self):
        self.assertEqual(infer_category("beer and chips", None), "Alcohol")


class TestParseAmount(unittest.TestCase):
    def test_plain_integer(self):
        self.assertEqual(parse("5 beer").amount, 5.0)

    def test_decimal_dot_and_comma(self):
        self.assertEqual(parse("1.55 beer").amount, 1.55)
        self.assertEqual(parse("12,50 at Rewe").amount, 12.5)

    def test_euro_symbol_before_or_after(self):
        self.assertEqual(parse("€5.99 coffee").amount, 5.99)
        self.assertEqual(parse("5,99€ coffee").amount, 5.99)
        self.assertEqual(parse("€ 7 coffee").amount, 7.0)

    def test_euro_words(self):
        self.assertEqual(parse("12.5 euro taxi").amount, 12.5)
        self.assertEqual(parse("8 EUR taxi").amount, 8.0)
        self.assertEqual(parse("EUR 9 taxi").amount, 9.0)

    def test_dollar_and_pound_symbols_are_accepted_and_removed(self):
        p = parse("Spent $45 at Whole Foods")
        self.assertEqual((p.amount, p.merchant), (45.0, "Whole Foods"))
        self.assertNotIn("$", p.description)
        self.assertEqual(parse("£3 coffee").amount, 3.0)

    def test_thousands_separators(self):
        self.assertEqual(parse("1.234,50 laptop").amount, 1234.5)
        self.assertEqual(parse("1,234.50 laptop").amount, 1234.5)
        self.assertEqual(parse("12.345,67 laptop").amount, 12345.67)

    def test_ambiguous_number_is_not_cut_into_a_wrong_amount(self):
        # "12.345" could be 12345 or 12.345: better no amount than a wrong one
        self.assertIsNone(parse("12.345 beer"))

    def test_currency_marked_number_wins_over_other_numbers(self):
        self.assertEqual(parse("2 pizzas for 15€").amount, 15.0)

    def test_no_amount_returns_none(self):
        self.assertIsNone(parse("no numbers here"))
        self.assertIsNone(parse(""))
        self.assertIsNone(parse("   "))

    def test_zero_amount_returns_none(self):
        self.assertIsNone(parse("0 beer"))

    def test_digits_of_a_date_are_not_the_amount(self):
        self.assertEqual(parse("beer on 03/04/2026 5").amount, 5.0)
        self.assertEqual(parse("On 2026-06-17: 1.55 beer").amount, 1.55)


class TestParseDate(unittest.TestCase):
    def test_default_is_today(self):
        self.assertEqual(parse("5 beer").date, "2026-06-17")

    def test_selected_date_wins(self):
        self.assertEqual(parse("5 beer", selected_date="2026-06-15").date, "2026-06-15")

    def test_selected_date_is_trimmed_to_ten_characters(self):
        self.assertEqual(parse("5 beer", selected_date="2026-06-15T00:00:00").date, "2026-06-15")

    def test_on_day_month_uses_current_year(self):
        self.assertEqual(parse("5 beer on 3/4").date, "2026-04-03")  # 3 April

    def test_on_day_month_year(self):
        self.assertEqual(parse("5 beer on 03.04.2025").date, "2025-04-03")
        self.assertEqual(parse("5 beer on 3-4-25").date, "2025-04-03")

    def test_iso_date_in_text(self):
        self.assertEqual(parse("5 beer 2026-05-01").date, "2026-05-01")

    def test_yesterday_and_today_words(self):
        self.assertEqual(parse("yesterday 3 beer").date, "2026-06-16")
        self.assertEqual(parse("gestern 3 beer").date, "2026-06-16")
        self.assertEqual(parse("3 beer today").date, "2026-06-17")
        self.assertEqual(parse("3 beer heute").date, "2026-06-17")

    def test_impossible_date_falls_back_to_today(self):
        self.assertEqual(parse("5 beer on 31/02").date, "2026-06-17")

    def test_date_words_are_not_left_in_the_description(self):
        self.assertEqual(parse("gestern 3 beer").description, "beer")


class TestParseMerchantAndDescription(unittest.TestCase):
    def test_at_merchant_for_item(self):
        p = parse("€9.49 at Edeka for milk")
        self.assertEqual((p.amount, p.merchant, p.description, p.category),
                         (9.49, "Edeka", "milk", "Groceries"))

    def test_leading_store_for_item(self):
        p = parse("Aldi for pink dress 12,50")
        self.assertEqual((p.amount, p.merchant, p.description, p.category),
                         (12.5, "Aldi", "pink dress", "Clothing & Fashion"))

    def test_leading_store_with_amount_first(self):
        p = parse("20€ Amazon for headphones")
        self.assertEqual((p.merchant, p.description, p.category),
                         ("Amazon", "headphones", "Electronics"))

    def test_euro_amount_at_store_for_item(self):
        p = parse("5€ at Rossmann for shampoo")
        self.assertEqual((p.amount, p.merchant, p.description, p.category),
                         (5.0, "Rossmann", "shampoo", "Personal Care"))

    def test_german_bei_and_fuer(self):
        p = parse("bei Rewe 12,50")
        self.assertEqual((p.amount, p.merchant, p.category), (12.5, "Rewe", "Groceries"))
        p = parse("Tedi für Spielzeug 4,99")
        self.assertEqual((p.merchant, p.description), ("Tedi", "Spielzeug"))

    def test_item_then_at_store_keeps_the_item_as_description(self):
        p = parse("5 beer at Edeka")
        self.assertEqual((p.merchant, p.description, p.category), ("Edeka", "beer", "Alcohol"))

    def test_item_without_store(self):
        p = parse("5 beer")
        self.assertEqual((p.merchant, p.description, p.category), (None, "beer", "Alcohol"))

    def test_at_store_only_uses_store_as_description(self):
        p = parse("5.99 at Edeka")
        self.assertEqual((p.merchant, p.description, p.category), ("Edeka", "Edeka", "Groceries"))

    def test_at_sign(self):
        self.assertEqual(parse("4 coffee @ Starbucks").merchant, "Starbucks")

    def test_multi_word_merchant(self):
        p = parse("30 at Deutsche Bahn for ticket")
        self.assertEqual((p.merchant, p.description, p.category),
                         ("Deutsche Bahn", "ticket", "Commute"))

    def test_merchant_is_normalised_to_canonical_name(self):
        self.assertEqual(parse("3 at EDEKA").merchant, "Edeka")
        self.assertEqual(parse("3 at muller").merchant, "Müller")

    def test_known_store_found_anywhere_in_text(self):
        p = parse("Lidl 14,20 weekly shop")
        self.assertEqual(p.merchant, "Lidl")
        self.assertEqual(p.category, "Groceries")

    def test_ambiguous_store_words_are_not_stores_mid_sentence(self):
        for text in ("action movie 10", "total 12 euro cinema", "shell necklace 5"):
            self.assertIsNone(parse(text).merchant, text)

    def test_ambiguous_store_names_work_when_leading_or_after_at(self):
        self.assertEqual(parse("Action for socks 5").merchant, "Action")
        self.assertEqual(parse("5€ at Action for socks").merchant, "Action")

    def test_merchant_does_not_swallow_the_for_clause_or_date(self):
        p = parse("5 beer at Edeka on 03/04/2026")
        self.assertEqual((p.merchant, p.date), ("Edeka", "2026-04-03"))

    def test_date_prefix_is_removed(self):
        p = parse("On 2026-06-17: €12.50 at Edeka")
        self.assertEqual((p.amount, p.merchant, p.date), (12.5, "Edeka", "2026-06-17"))

    def test_description_is_never_empty(self):
        self.assertEqual(parse("12").description, "Expense")

    def test_result_is_a_parsed_expense_with_valid_category(self):
        p = parse("€9.49 at Edeka")
        self.assertIsInstance(p, ParsedExpense)
        self.assertIn(p.category, CATEGORIES)

    def test_leading_to_is_dropped_from_the_description(self):
        self.assertEqual(parse("uber to airport 23").description, "airport")

    def test_filler_words_are_dropped_from_the_description(self):
        self.assertEqual(parse("spent 5 on beer").description, "beer")
        self.assertEqual(parse("paid 12 euro for lunch").description, "lunch")


if __name__ == "__main__":
    unittest.main()
