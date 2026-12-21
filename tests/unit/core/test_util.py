import pytest

from qtracker.core.util import (
    is_valid_hex_color,
    normalize_hex_color,
    split_indexes_text,
    suggest_next_particle_id,
)


def test_color_validation_and_normalization():
    assert is_valid_hex_color("#aabbcc")
    assert is_valid_hex_color("#AABBCCDD")
    assert not is_valid_hex_color("aabbcc")
    assert not is_valid_hex_color("#abc")
    assert not is_valid_hex_color(None)  # type: ignore[arg-type]
    assert normalize_hex_color("#aabbcc") == "#AABBCC"
    with pytest.raises(ValueError):
        normalize_hex_color("bad")


def test_split_indexes_text():
    assert split_indexes_text("1 3 5 7 9") == {1, 3, 5, 7, 9}
    assert split_indexes_text("1-5 10,15") == {1, 2, 3, 4, 5, 10, 15}
    assert split_indexes_text("5-1") == {1, 2, 3, 4, 5}
    assert split_indexes_text("") == set()
    assert split_indexes_text("abc, ,") == set()


def test_suggest_next_particle_id():
    assert suggest_next_particle_id([]) == 1
    assert suggest_next_particle_id([1, 4, 2]) == 5
    assert suggest_next_particle_id(["3", None, "x", -5]) == 4
