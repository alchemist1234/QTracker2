from qtracker.core.util import angle_to_y, distance, split_indexes_text, suggest_next_particle_id


def test_core_util_helpers_roundtrip():
    assert split_indexes_text("1 3 5 7 9") == {1, 3, 5, 7, 9}
    assert split_indexes_text("1-5 10,15") == {1, 2, 3, 4, 5, 10, 15}
    assert split_indexes_text("") == set()
    assert suggest_next_particle_id([1, 4, 2]) == 5
    assert suggest_next_particle_id([]) == 1
    assert angle_to_y(0, 0, 0, 1) == 0
    assert angle_to_y(0, 0, 1, 0) == 90
    assert distance(0, 0, 3, 4) == 5
