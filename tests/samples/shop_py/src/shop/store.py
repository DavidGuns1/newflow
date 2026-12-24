"""Keeps the prices in a file."""

import sqlite3
from contextlib import closing


def save(file, prices):
    """Add these prices to the file."""
    with closing(sqlite3.connect(file)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS price (value INTEGER)")
        db.executemany("INSERT INTO price VALUES (?)", [(price,) for price in prices])


def load(file):
    """All prices in the file."""
    with closing(sqlite3.connect(file)) as db:
        return [value for (value,) in db.execute("SELECT value FROM price ORDER BY rowid")]
