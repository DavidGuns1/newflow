import pytest
from calc import add, describe


def test_add():
    assert add(2, 3) == 5


@pytest.mark.parametrize("price", [1, 2], ids=["один", "a::b [c]"])
def test_describe(price):
    assert describe(price) == f"{price} EUR"


class TestСкидка:
    def test_русское_имя(self):
        assert add(10, -3) == 7


@pytest.mark.skip(reason="not today")
def test_later():
    raise AssertionError
