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
