import io
import unittest
from contextlib import redirect_stderr, redirect_stdout

from split_bill.cli import main


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class MainTest(unittest.TestCase):
    def test_prints_one_line_per_person(self):
        code, out, err = run("60", "Ana", "Luis", "Marta")
        self.assertEqual(code, 0)
        self.assertEqual(out, "Ana: 20,00 €\nLuis: 20,00 €\nMarta: 20,00 €\n")
        self.assertEqual(err, "")

    def test_missing_arguments_show_usage(self):
        for argv in ((), ("60",)):
            with self.subTest(argv=argv):
                code, out, err = run(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("Uso:", err)

    def test_invalid_amount_shows_error(self):
        code, out, err = run("abc", "Ana")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("importe no válido", err)

    def test_help_in_any_position(self):
        for argv in (("-h",), ("--help",), ("60", "Ana", "-h"), ("60", "Ana", "--help")):
            with self.subTest(argv=argv):
                code, out, err = run(*argv)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Uso:", out)

    def test_decimal_amount_with_leftover_cents(self):
        code, out, err = run("12,50", "Ana", "Luis", "Marta")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "Ana: 4,17 €\nLuis: 4,17 €\nMarta: 4,16 €\n")

    def test_invalid_names_show_error(self):
        cases = {
            ("12,50", "€", "Ana"): "nombre no válido: '€'",
            ("60", "Ana", "ana"): "nombre repetido: 'ana'",
            ("60", "Ana", "-help"): "nombre no válido: '-help'",
            ("60", "Ana,Luis"): "nombre no válido: 'Ana,Luis'",
        }
        for argv, message in cases.items():
            with self.subTest(argv=argv):
                code, out, err = run(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(message, err)

    def test_weights_are_printed_proportionally(self):
        code, out, err = run("60", "Ana", "Luis:2", "Marta")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "Ana: 15,00 €\nLuis: 30,00 €\nMarta: 15,00 €\n")

    def test_weighted_example_with_leftover_cents(self):
        code, out, err = run("10", "Ana", "Luis:2", "Marta:4")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "Ana: 1,43 €\nLuis: 2,86 €\nMarta: 5,71 €\n")

    def test_ten_euros_with_weights_adds_up_to_ten_euros(self):
        code, out, err = run("10", "Ana:2", "Luis", "Marta:3")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "Ana: 3,34 €\nLuis: 1,66 €\nMarta: 5,00 €\n")

    def test_weight_one_prints_the_same_as_no_weight(self):
        self.assertEqual(run("60", "Ana:1", "Luis"), run("60", "Ana", "Luis"))

    def test_tidied_weight_prints_the_same_as_clean_weight(self):
        self.assertEqual(run("60", "Ana", "Luis : 2,"), run("60", "Ana", "Luis:2"))

    def test_single_person_with_weight_pays_everything(self):
        code, out, err = run("12,50", "Ana:3")
        self.assertEqual((code, out, err), (0, "Ana: 12,50 €\n", ""))

    def test_invalid_weight_shows_error_and_exit_code_2(self):
        for person in ("Ana:0", "Ana:-1", "Ana:1.5", "Ana:abc", "Ana:", "Ana:2:3"):
            with self.subTest(person=person):
                code, out, err = run("60", "Luis", person)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("peso no válido", err)
                self.assertIn("entero mayor que 0", err)
                self.assertIn(repr(person), err)

    def test_repeated_name_with_weight_shows_error(self):
        code, out, err = run("60", "Ana", "ana:2")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("nombre repetido", err)
