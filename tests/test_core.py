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

    def test_weights_split_proportionally(self):
        self.assertEqual(
            split(6000, ["Ana", "Luis:2", "Marta"]),
            {"Ana": 1500, "Luis": 3000, "Marta": 1500},
        )

    def test_weighted_leftover_cents_go_to_first_people(self):
        self.assertEqual(
            split(1000, ["Ana", "Luis:2", "Marta:4"]),
            {"Ana": 143, "Luis": 286, "Marta": 571},
        )

    def test_weight_one_is_the_same_as_no_weight(self):
        self.assertEqual(
            split(1001, ["Ana:1", "Luis", "Marta:1"]),
            {"Ana": 334, "Luis": 334, "Marta": 333},
        )
        self.assertEqual(split(1001, ["Ana:1"]), split(1001, ["Ana"]))

    def test_ten_euros_split_three_ways_with_weights_adds_up_exactly(self):
        self.assertEqual(
            split(1000, ["Ana:2", "Luis", "Marta:3"]),
            {"Ana": 334, "Luis": 166, "Marta": 500},
        )

    def test_weighted_shares_add_up_and_extra_cents_go_first(self):
        weight_sets = ([1, 2], [1, 2, 4], [3, 1, 1], [5, 7, 11, 13], [1000000, 1])
        for weights in weight_sets:
            people = [f"P{number}:{weight}" for number, weight in enumerate(weights)]
            total_weight = sum(weights)
            for total in (0, 1, 2, 99, 100, 1000, 1001, 99999):
                with self.subTest(total=total, weights=weights):
                    shares = split(total, people)
                    values = list(shares.values())
                    self.assertEqual(sum(values), total)
                    self.assertTrue(all(type(value) is int for value in values))
                    bases = [total * weight // total_weight for weight in weights]
                    extras = [value - base for value, base in zip(values, bases)]
                    self.assertTrue(set(extras) <= {0, 1})
                    self.assertEqual(extras, sorted(extras, reverse=True))

    def test_weights_that_are_not_positive_integers_are_rejected(self):
        weights = (
            "0", "00", "-1", "1.5", "1,5", "abc", "", "+2", "1_0",
            "\u00b2", "\u0662", "2:3", ",5", ",2",
        )
        for weight in weights:
            person = f"Ana:{weight}"
            with self.subTest(person=person):
                with self.assertRaisesRegex(ValueError, "peso no válido") as context:
                    split(100, ["Luis", person])
                self.assertIn(repr(person), str(context.exception))
                self.assertIn("entero mayor que 0", str(context.exception))

    def test_weight_spacing_and_trailing_commas_are_tidied(self):
        expected = split(600, ["Ana", "Luis:2"])
        self.assertEqual(expected, {"Ana": 200, "Luis": 400})
        for person in ("Luis:2,", ",Luis:2,", "Luis : 2", " Luis:2 "):
            with self.subTest(person=person):
                self.assertEqual(split(600, ["Ana", person]), expected)

    def test_repeated_or_empty_names_with_weights_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "nombre repetido"):
            split(100, ["Ana", "ana:2"])
        with self.assertRaisesRegex(ValueError, "nombre no válido"):
            split(100, ["Ana", ":2"])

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
