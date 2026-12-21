from src.util.frame_range import next_loaded_frame, resolve_legacy_range


def test_resolve_defaults_to_full_video():
    resolution = resolve_legacy_range(1, 0, 100)
    assert (resolution.start, resolution.end) == (0, 100)
    assert resolution.warnings == ()


def test_resolve_legacy_inclusive_stop():
    resolution = resolve_legacy_range(5, 10, 100)
    assert (resolution.start, resolution.end) == (4, 10)
    assert resolution.warnings == ()


def test_resolve_clamps_and_warns_invalid_values():
    resolution = resolve_legacy_range(0, 500, 100)
    assert (resolution.start, resolution.end) == (0, 100)
    assert any("结束帧" in w for w in resolution.warnings)
    assert any("起始帧" in w for w in resolution.warnings)


def test_resolve_start_beyond_video_resets_to_first_frame():
    resolution = resolve_legacy_range(200, 0, 100)
    assert (resolution.start, resolution.end) == (0, 100)
    assert any("重置为第 1 帧" in w for w in resolution.warnings)


def test_resolve_start_greater_than_stop_is_corrected():
    resolution = resolve_legacy_range(20, 10, 100)
    assert (resolution.start, resolution.end) == (9, 10)
    assert any("大于结束帧" in w for w in resolution.warnings)


def test_resolve_zero_frames():
    resolution = resolve_legacy_range(1, 0, 0)
    assert (resolution.start, resolution.end) == (0, 0)
    assert resolution.warnings


def test_next_loaded_frame_wraps_within_loaded_range():
    assert next_loaded_frame({1, 2, 3}, 1) == 2
    assert next_loaded_frame({1, 2, 3}, 3) == 1
    assert next_loaded_frame({5, 6, 7}, 7) == 5
    assert next_loaded_frame({5, 6, 7}, -1) == 5
    assert next_loaded_frame(set(), 0) is None
