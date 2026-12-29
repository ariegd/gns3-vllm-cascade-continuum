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

    def test_ten_euros_split_three_ways_adds_up_to_ten_euros(self):
        shares = split(1000, ["Ana", "Luis", "Marta"])
        self.assertEqual(sum(shares.values()), 1000)
        self.assertEqual(set(shares), {"Ana", "Luis", "Marta"})

    def test_single_person_pays_everything(self):
        self.assertEqual(split(1001, ["Ana"]), {"Ana": 1001})

    def test_fewer_cents_than_people(self):
        self.assertEqual(
            split(2, ["Ana", "Luis", "Marta"]), {"Ana": 1, "Luis": 1, "Marta": 0}
        )

    def test_shares_always_add_up_and_differ_by_one_cent_at_most(self):
        for count in range(1, 12):
            people = [f"P{number}" for number in range(count)]
            for total in (0, 1, 2, 99, 100, 1001, 1250, 99999):
                with self.subTest(total=total, count=count):
                    shares = split(total, people)
                    self.assertEqual(list(shares), people)
                    self.assertEqual(sum(shares.values()), total)
                    self.assertLessEqual(
                        max(shares.values()) - min(shares.values()), 1
                    )

    def test_names_are_tidied(self):
        self.assertEqual(
            split(300, [",Ana,", " Luis ", "Ana  María"]),
            {"Ana": 100, "Luis": 100, "Ana María": 100},
        )

    def test_names_without_letters_or_digits_are_rejected(self):
        for name in ("", "   ", "€", ",", "-"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "nombre no válido"):
                    split(100, ["Ana", name])

    def test_names_starting_with_hyphen_are_rejected(self):
        for name in ("-help", "--ayuda", " -x", ",-x"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "nombre no válido"):
                    split(100, ["Ana", name])

    def test_names_with_inner_comma_are_rejected(self):
        for name in ("Ana,Luis", "Ana, Luis", ",Ana,Luis,"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "nombre no válido"):
                    split(100, [name])

    def test_hyphen_inside_name_is_allowed(self):
        self.assertEqual(split(100, ["Ana-María"]), {"Ana-María": 100})

    def test_repeated_names_ignore_special_case_forms(self):
        with self.assertRaisesRegex(ValueError, "nombre repetido"):
            split(100, ["Weiß", "WEISS"])

    def test_repeated_names_are_rejected(self):
        for name in ("Jos\u00e9", "jos\u00e9", "Jos\u00e9 ", "Jos\u00e9,", "Jose\u0301"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "nombre repetido"):
                    split(100, ["Jos\u00e9", name])

    def test_invalid_input(self):
        for total, people in ((100, []), (-1, ["Ana"])):
            with self.subTest(total=total, people=people):
                with self.assertRaises(ValueError):
                    split(total, people)


class FormatEurosTest(unittest.TestCase):
    def test_format(self):
        for cents, text in {1250: "12,50 €", 5: "0,05 €", 0: "0,00 €"}.items():
            with self.subTest(cents=cents):
                self.assertEqual(format_euros(cents), text)
