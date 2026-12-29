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
