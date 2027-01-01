"""Command-line interface."""

import sys

from .core import format_euros, parse_amount, split

USAGE = "Uso: python -m split_bill IMPORTE PERSONA[:PESO] [PERSONA[:PESO] ...]"


def main(argv):
    """Run the app with the given arguments and return the exit code."""
    if "-h" in argv or "--help" in argv:
        print(USAGE)
        return 0
    if len(argv) < 2:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        shares = split(parse_amount(argv[0]), argv[1:])
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    for person, cents in shares.items():
        print(f"{person}: {format_euros(cents)}")
    return 0
