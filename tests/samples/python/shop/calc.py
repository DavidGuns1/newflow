"""Functions whose executed lines the tests of the kit know by number."""

LIMIT = 10


def add(a, b):
    a += b
    return a


def describe(price, currency="EUR"):
    return " ".join([
        str(price),
        currency,
    ])


def never(value):
    if value > LIMIT:
        return "big"
    return "small"
