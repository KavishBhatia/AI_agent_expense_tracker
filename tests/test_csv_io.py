# tests/test_csv_io.py
import unittest

from expense_tracker_agent.csv_io import decode_csv, parse_amount, read_csv_bytes


class TestDecodeCsv(unittest.TestCase):
    def test_utf8(self):
        self.assertEqual(decode_csv("Müller;4,50\n".encode("utf-8")), "Müller;4,50\n")

    def test_utf8_bom_is_stripped(self):
        # Excel's "CSV UTF-8" starts with a BOM; left in, it would corrupt the first header name
        text = decode_csv("﻿Date,Cost\n".encode("utf-8"))
        self.assertEqual(text, "Date,Cost\n")

    def test_windows_1252_german_excel_export(self):
        raw = "Müller;5,00 €\n".encode("cp1252")
        self.assertEqual(decode_csv(raw), "Müller;5,00 €\n")  # the euro sign survives

    def test_latin1_text(self):
        self.assertEqual(decode_csv("Café\n".encode("latin-1")), "Café\n")

    def test_bytes_undefined_in_cp1252_still_decode_via_latin1(self):
        raw = b"a\x81b\x8d\n"  # 0x81 and 0x8d are undefined in cp1252
        self.assertEqual(decode_csv(raw), "a\x81b\x8d\n")

    def test_never_raises_on_arbitrary_bytes(self):
        decode_csv(bytes(range(256)))

    def test_empty(self):
        self.assertEqual(decode_csv(b""), "")


class TestReadCsvBytes(unittest.TestCase):
    def test_comma_file(self):
        df = read_csv_bytes(b"Date,Cost,Shop\n10/06/2026,9.49,Edeka\n")
        self.assertEqual(list(df.columns), ["Date", "Cost", "Shop"])
        self.assertEqual(len(df), 1)

    def test_semicolon_file_is_detected(self):
        df = read_csv_bytes("Datum;Kosten;Laden\n10.06.2026;9,49;Müller\n".encode("cp1252"))
        self.assertEqual(list(df.columns), ["Datum", "Kosten", "Laden"])
        self.assertEqual(df.iloc[0]["Laden"], "Müller")

    def test_tab_file_is_detected(self):
        df = read_csv_bytes(b"Date\tCost\n10/06/2026\t9.49\n")
        self.assertEqual(list(df.columns), ["Date", "Cost"])

    def test_bom_does_not_end_up_in_the_first_header(self):
        df = read_csv_bytes("﻿Date,Cost\n10/06/2026,5\n".encode("utf-8"))
        self.assertEqual(list(df.columns), ["Date", "Cost"])

    def test_dtype_str_keeps_the_raw_text(self):
        df = read_csv_bytes(b"Date,Cost\n10/06/2026,9.50\n", dtype=str)
        self.assertEqual(df.iloc[0]["Cost"], "9.50")  # not 9.5

    def test_quoted_decimal_comma_in_a_comma_file(self):
        df = read_csv_bytes(b'Date,Cost,Shop\n10/06/2026,"9,49",Edeka\n', dtype=str)
        self.assertEqual(list(df.columns), ["Date", "Cost", "Shop"])
        self.assertEqual(df.iloc[0]["Cost"], "9,49")

    def test_single_column_file_falls_back_to_the_default_reader(self):
        df = read_csv_bytes(b"amount\n5\n6\n")
        self.assertEqual(len(df), 2)

    def test_empty_file_raises(self):
        with self.assertRaises(Exception):
            read_csv_bytes(b"")


class TestParseAmount(unittest.TestCase):
    def check(self, raw, expected):
        self.assertAlmostEqual(parse_amount(raw), expected, places=6, msg=repr(raw))

    def test_plain_numbers(self):
        for raw, expected in (("5", 5.0), ("5.5", 5.5), ("9.49", 9.49), ("0.99", 0.99),
                              (" 12 ", 12.0), (".5", 0.5), ("5.", 5.0)):
            self.check(raw, expected)

    def test_decimal_comma(self):
        self.check("9,49", 9.49)
        self.check("12,5", 12.5)
        self.check("0,99", 0.99)

    def test_thousands_with_the_other_separator_as_decimal(self):
        self.check("1,234.50", 1234.5)       # English
        self.check("1.234,50", 1234.5)       # German
        self.check("12.345,67", 12345.67)
        self.check("1,234,567.89", 1234567.89)
        self.check("1.234.567,89", 1234567.89)

    def test_thousands_only_with_repeated_separators(self):
        self.check("1,234,567", 1234567.0)
        self.check("1.234.567", 1234567.0)

    def test_single_separator_followed_by_three_digits_is_a_decimal(self):
        # ambiguous ("1,234" is 1234 in English, 1.234 in German); kept as the old behaviour
        self.check("1,234", 1.234)

    def test_spaces_as_thousands_separators(self):
        self.check("1 234,50", 1234.5)
        self.check("1 234,50", 1234.5)   # non-breaking space
        self.check("1 234,50", 1234.5)   # narrow no-break space

    def test_currency_symbols_and_words_are_stripped(self):
        for raw, expected in (("€5,99", 5.99), ("5,99 €", 5.99), ("5,99€", 5.99), ("$1,234.50", 1234.5),
                              ("£3", 3.0), ("12 EUR", 12.0), ("EUR 12", 12.0), ("12 euro", 12.0),
                              ("€ 1.234,50", 1234.5)):
            self.check(raw, expected)

    def test_signs(self):
        self.check("-5,00", -5.0)
        self.check("+5", 5.0)
        self.check("-1.234,50", -1234.5)

    def test_numbers_that_are_already_numeric(self):
        self.check(12, 12.0)
        self.check(12.5, 12.5)

    def test_invalid_values_raise(self):
        for raw in ("", "   ", "abc", "5 apples", "1,2,3x", "--5", "5-", "nan", "inf", None,
                    float("nan"), float("inf"), True, "€", "1.2.3,4.5"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_amount(raw)


if __name__ == "__main__":
    unittest.main()
