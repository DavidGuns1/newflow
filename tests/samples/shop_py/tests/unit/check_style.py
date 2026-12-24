from pathlib import Path


def test_links_have_a_color():
    assert "color" in Path(__file__).parents[2].joinpath("web/style.css").read_text(encoding="utf-8")
