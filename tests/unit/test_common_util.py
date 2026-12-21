from src.util.common_util import angle_to_y, distance, split_indexes_text, suggest_next_particle_id


def test_split_indexes_text():
    assert split_indexes_text("1 3 5 7 9") == {1, 3, 5, 7, 9}
    assert split_indexes_text("1-5 10,15") == {1, 2, 3, 4, 5, 10, 15}
    assert split_indexes_text("") == set()
    assert split_indexes_text("abc") == set()
    assert split_indexes_text("5-1") == {1, 2, 3, 4, 5}


def test_angle_and_distance():
    assert angle_to_y(0, 0, 0, 1) == 0
    assert angle_to_y(0, 0, 1, 0) == 90
    assert angle_to_y(0, 0, 0, -1) == 180
    assert angle_to_y(0, 0, -1, 0) == 270
    assert distance(0, 0, 3, 4) == 5


def test_suggest_next_particle_id():
    assert suggest_next_particle_id([]) == 1
    assert suggest_next_particle_id([1, 2, 3]) == 4
    assert suggest_next_particle_id([5, 1, 3]) == 6
    assert suggest_next_particle_id(["2", 4, None, "bad"]) == 5
    assert suggest_next_particle_id([-1, 0]) == 1
