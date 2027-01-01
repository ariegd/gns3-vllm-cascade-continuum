"""Bill-splitting logic. Money is always an int number of cents."""

import re
import unicodedata

_AMOUNT = re.compile(r"([0-9]+)(?:[.,]([0-9]{1,2}))?")
_WEIGHT = re.compile(r"[0-9]+")


def parse_amount(text):
    """Convert "12,50" or "12.5" to cents; raise ValueError if invalid."""
    match = _AMOUNT.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"importe no válido: {text!r}")
    euros, decimals = match.groups()
    return int(euros) * 100 + int((decimals or "").ljust(2, "0"))


def clean_names(people):
    """Return tidy names; raise ValueError if one is invalid or repeated.

    Anything from the first ":" on is a weight and is ignored here.
    Surrounding commas and extra spaces are dropped, and names that differ
    only in case count as repeated. A leading hyphen is rejected because it
    is most likely a mistyped option, and an inner comma because it most
    likely joins several people.
    """
    names = []
    seen = set()
    for person in people:
        text = person.partition(":")[0]
        name = unicodedata.normalize("NFC", " ".join(text.split())).strip(", ")
        if (
            name.startswith("-")
            or "," in name
            or not any(char.isalnum() for char in name)
        ):
            raise ValueError(f"nombre no válido: {person!r}")
        key = name.casefold()
        if key in seen:
            raise ValueError(f"nombre repetido: {name!r}")
        seen.add(key)
        names.append(name)
    return names


def parse_weight(person):
    """Return the weight in "name:weight", or 1 if there is no ":"."""
    _, colon, text = person.partition(":")
    if not colon:
        return 1
    digits = " ".join(text.split()).rstrip(", ")
    if _WEIGHT.fullmatch(digits) is None or int(digits) == 0:
        raise ValueError(
            f"peso no válido: {person!r} (tiene que ser un entero mayor que 0)"
        )
    return int(digits)


def split(total, people):
    """Return {name: cents}, proportional to the weight of each person.

    Each item of people is "name" or "name:weight". The first people pay any
    leftover cents.
    """
    if total < 0:
        raise ValueError("el total no puede ser negativo")
    if not people:
        raise ValueError("hace falta al menos una persona")
    names = clean_names(people)
    weights = [parse_weight(person) for person in people]
    total_weight = sum(weights)
    shares = [total * weight // total_weight for weight in weights]
    leftover = total - sum(shares)
    return {
        name: share + (1 if index < leftover else 0)
        for index, (name, share) in enumerate(zip(names, shares))
    }


def format_euros(cents):
    """Format non-negative cents as "12,50 €"."""
    return f"{cents // 100},{cents % 100:02d} €"
