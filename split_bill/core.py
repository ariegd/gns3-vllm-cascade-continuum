"""Bill-splitting logic. Money is always an int number of cents."""

import re

_AMOUNT = re.compile(r"([0-9]+)(?:[.,]([0-9]{1,2}))?")


def parse_amount(text):
    """Convert "12,50" or "12.5" to cents; raise ValueError if invalid."""
    match = _AMOUNT.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"importe no válido: {text!r}")
    euros, decimals = match.groups()
    return int(euros) * 100 + int((decimals or "").ljust(2, "0"))


def split(total, people):
    """Return {person: cents}; the first people pay any leftover cents."""
    if total < 0:
        raise ValueError("el total no puede ser negativo")
    if not people:
        raise ValueError("hace falta al menos una persona")
    if len(set(people)) != len(people):
        raise ValueError("hay nombres repetidos")
    share, leftover = divmod(total, len(people))
    return {
        person: share + (1 if index < leftover else 0)
        for index, person in enumerate(people)
    }


def format_euros(cents):
    """Format non-negative cents as "12,50 €"."""
    return f"{cents // 100},{cents % 100:02d} €"
