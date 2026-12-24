import inspect

from shop.cart import total


def test_total_takes_the_prices():
    assert [*inspect.signature(total).parameters] == ["prices"]
