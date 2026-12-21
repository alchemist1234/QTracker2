import pytest

from qtracker.core.models import ROI
from qtracker.ui.canvas.geometry import (
    ViewTransform,
    clamp_move_delta,
    hit_test_particles,
    move_roi,
    resize_roi,
    roi_from_drag,
    roi_handle_hit,
    select_in_rect,
)


def test_view_transform_roundtrip_and_fit():
    t = ViewTransform.fit((200, 100), (400, 300), margin=0.98)
    # min(2.0, 3.0)*0.98 = 1.96
    assert t.scale == pytest.approx(1.96)
    assert t.ox == pytest.approx((400 - 200 * 1.96) / 2)
    assert t.oy == pytest.approx((300 - 100 * 1.96) / 2)
    for x, y in [(0, 0), (50, 25), (199.5, 99.5)]:
        vx, vy = t.to_view(x, y)
        assert t.to_image(vx, vy) == pytest.approx((x, y))
    # image fits inside view
    assert t.to_view(0, 0)[0] >= 0 and t.to_view(200, 100)[0] <= 400
    assert t.to_view(0, 0)[1] >= 0 and t.to_view(200, 100)[1] <= 300
    assert ViewTransform.fit((0, 0), (100, 100)) == ViewTransform(1.0, 0.0, 0.0)


def test_hit_test_particles_nearest_and_tie():
    t = ViewTransform(2.0, 10.0, 5.0)
    points = [(5, 10.0, 10.0), (2, 12.0, 10.0), (1, 12.0, 10.0), (9, 60.0, 10.0)]
    # view position of image (10,10) = (30,25)
    assert hit_test_particles(points, (10, 10), t, radius_px=4) == 5
    # near image (12,10): tracks 1 and 2 overlap -> smaller id wins
    assert hit_test_particles(points, (12, 10), t, radius_px=4) == 1
    # far outside radius returns None
    assert hit_test_particles(points, (40, 10), t, radius_px=4) is None
    assert hit_test_particles([], (0, 0), t, 4) is None
    # tolerance dominates small radius
    tiny = ViewTransform(0.01, 0, 0)
    assert hit_test_particles([(1, 100.0, 100.0)], (100.0, 100.5), tiny, 4, tolerance_screen=6) == 1


def test_select_in_rect_normalizes_and_boundaries():
    points = [(1, 1.0, 1.0), (2, 5.0, 5.0), (3, 10.0, 10.0), (4, 20.0, 20.0)]
    assert select_in_rect(points, (0, 0, 10, 10)) == frozenset({1, 2, 3})
    assert select_in_rect(points, (10, 10, 0, 0)) == frozenset({1, 2, 3})
    assert select_in_rect(points, (4, 4, 6, 6)) == frozenset({2})
    assert select_in_rect(points, (11, 11, 19, 19)) == frozenset()
    assert select_in_rect([], (0, 0, 1, 1)) == frozenset()


def test_clamp_move_delta():
    points = [(10.0, 10.0), (50.0, 20.0)]
    assert clamp_move_delta(points, 5.0, -3.0, 100, 80) == (5.0, -3.0)
    # left boundary: min x=10 -> dx >= -10
    assert clamp_move_delta(points, -30.0, 0.0, 100, 80) == (-10.0, 0.0)
    # right boundary: max x=50 -> dx <= 49
    assert clamp_move_delta(points, 100.0, 0.0, 100, 80) == (49.0, 0.0)
    # top/bottom
    assert clamp_move_delta(points, 0.0, -50.0, 100, 80) == (0.0, -10.0)
    assert clamp_move_delta(points, 0.0, 100.0, 100, 80) == (0.0, 59.0)
    assert clamp_move_delta([], 2.0, 3.0, 100, 80) == (2.0, 3.0)
    # impossible span -> no movement
    assert clamp_move_delta([(0.0, 0.0), (150.0, 0.0)], 5.0, 0.0, 100, 80) == (0.0, 0.0)


def test_roi_handle_hit_and_resize():
    roi = ROI(10, 10, 40, 20)  # x1=50, y1=30
    assert roi_handle_hit(roi, (10, 10), 3) == "nw"
    assert roi_handle_hit(roi, (50, 10), 3) == "ne"
    assert roi_handle_hit(roi, (50, 30), 3) == "se"
    assert roi_handle_hit(roi, (10, 30), 3) == "sw"
    assert roi_handle_hit(roi, (30, 10), 3) == "n"
    assert roi_handle_hit(roi, (50, 20), 3) == "e"
    assert roi_handle_hit(roi, (30, 30), 3) == "s"
    assert roi_handle_hit(roi, (10, 20), 3) == "w"
    assert roi_handle_hit(roi, (30, 20), 1) == "move"
    assert roi_handle_hit(roi, (5, 5), 1) is None
    assert roi_handle_hit(roi, (55, 20), 3) is None

    # resize se
    resized = resize_roi(roi, "se", (60, 25), (100, 80))
    assert resized == ROI(10, 10, 50, 15)
    # resize nw clamps to image origin
    resized = resize_roi(roi, "nw", (-5, -5), (100, 80))
    assert resized == ROI(0, 0, 50, 30)
    # resize e with min size enforcement
    resized = resize_roi(roi, "e", (12, 20), (100, 80), min_size=4)
    assert resized == ROI(10, 10, 4, 20)
    # resize w with min size enforcement
    resized = resize_roi(roi, "w", (48, 20), (100, 80), min_size=4)
    assert resized == ROI(46, 10, 4, 20)
    # resize n clamp to image bottom edge
    resized = resize_roi(roi, "n", (20, 200), (100, 80), min_size=4)
    assert resized.y1 == 30 and resized.h == 4
    # clamp image bounds for s handle
    resized = resize_roi(roi, "s", (20, 200), (100, 80))
    assert resized == ROI(10, 10, 40, 70)
    # move helpers
    assert resize_roi(roi, "move", (5, 5), (100, 80)) == ROI(15, 15, 40, 20)
    assert resize_roi(roi, "move", (95, 75), (100, 80), origin=(0, 0)) == ROI(60, 60, 40, 20)
    assert move_roi(roi, -100, 100, (100, 80)) == ROI(0, 60, 40, 20)
    # invalid handle / degenerate image returns original
    assert resize_roi(roi, "bad", (0, 0), (100, 80)) == roi
    assert resize_roi(roi, "se", (99, 79), (0, 0)) == roi


def test_roi_from_drag_min_size_and_clamp():
    roi = roi_from_drag((10, 10), (50, 30), (100, 80))
    assert roi == ROI(10, 10, 40, 20)
    # tiny drag still yields min 4x4
    tiny = roi_from_drag((10, 10), (11, 11), (100, 80), min_size=4)
    assert tiny.w >= 4 and tiny.h >= 4
    # drag from outside gets clamped
    clamped = roi_from_drag((-20, -20), (200, 200), (100, 80))
    assert clamped == ROI(0, 0, 100, 80)
    # reverse drag
    reverse = roi_from_drag((50, 30), (10, 10), (100, 80))
    assert reverse == ROI(10, 10, 40, 20)
    assert roi_from_drag((0, 0), (1, 1), (0, 0)) is None
