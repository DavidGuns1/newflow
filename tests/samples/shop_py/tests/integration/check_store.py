from shop import store
from shop.cart import total


def test_the_prices_in_a_file(tmp_path):
    store.save(tmp_path / "shop.db", [60, 50])
    assert total(store.load(tmp_path / "shop.db")) >= 100
