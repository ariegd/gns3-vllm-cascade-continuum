import unittest

from split_bill.core import format_euros, parse_amount, split


class ParseAmountTest(unittest.TestCase):
    def test_valid_amounts(self):
        cases = {"60": 6000, "12,50": 1250, "12.5": 1250, "0,05": 5, " 7 ": 700}
        for text, cents in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text), cents)

    def test_invalid_amounts(self):
        for text in ("", "abc", "-5", "12,", ",5", "1,234", "1.234,50"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_amount(text)


class SplitTest(unittest.TestCase):
    def test_even_split(self):
        self.assertEqual(
            split(6000, ["Ana", "Luis", "Marta"]),
            {"Ana": 2000, "Luis": 2000, "Marta": 2000},
        )

    def test_leftover_cents_go_to_first_people(self):
        shares = split(1001, ["Ana", "Luis", "Marta"])
        self.assertEqual(shares, {"Ana": 334, "Luis": 334, "Marta": 333})
        self.assertEqual(sum(shares.values()), 1001)

    def test_invalid_input(self):
        for total, people in ((100, []), (100, ["Ana", "Ana"]), (-1, ["Ana"])):
            with self.subTest(total=total, people=people):
                with self.assertRaises(ValueError):
                    split(total, people)


class FormatEurosTest(unittest.TestCase):
    def test_format(self):
        for cents, text in {1250: "12,50 €", 5: "0,05 €", 0: "0,00 €"}.items():
            with self.subTest(cents=cents):
                self.assertEqual(format_euros(cents), text)
