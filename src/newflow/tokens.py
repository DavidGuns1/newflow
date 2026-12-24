"""How much of the context a text takes. An estimate on the safe side, the same for every model."""


def _quarters(text: str) -> int:
    plain = len(text.encode("ascii", "ignore"))
    return plain + 2 * (len(text) - plain)


def estimate(text: str) -> int:
    """ASCII characters / 4 + other characters / 2, rounded up."""
    return -(-_quarters(text) // 4)


def cut(text: str, limit: int) -> str:
    """The first whole lines that fit into `limit` tokens, "" when not even the first one does."""
    room = 4 * limit
    kept = []
    for line in text.splitlines(keepends=True):
        room -= _quarters(line)
        if room < 0:
            break
        kept.append(line)
    return "".join(kept)
