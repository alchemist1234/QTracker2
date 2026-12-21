from fractions import Fraction

import pytest

from qtracker.core.models import Calibration, FrameRange, Track, TrackSet, VideoMeta
from qtracker.core.params import (
    DisplaySettings,
    GradientStop,
    default_speed_gradient,
)
from qtracker.core.render import (
    DisplayList,
    DrawLabel,
    DrawPoint,
    DrawPolyline,
    DrawScaleBar,
    ViewState,
    build_display_list,
    estimate_text_size,
    interpolate_gradient,
    nice_number,
    nice_scale_bar_length,
)
from qtracker.core.timebase import TimeBase
from qtracker.core.util import hex_to_rgb, hex_to_rgba, rgb_to_hex, rgba_to_hex


def _track_set():
    t1 = Track(1, [0, 1, 2, 3], [0, 10, 20, 30], [0, 0, 0, 0])
    t2 = Track(2, [1, 2, 3], [5, 15, 25], [10, 10, 10])
    t3 = Track(3, [0, 3], [50, 60], [50, 60])
    t4 = Track(4, [0, 1], [70, 80], [70, 80])  # absent at frame 3
    return TrackSet.from_tracks([t1, t2, t3, t4], next_id=5)


def _timebase(width=100, height=80, fps=10):
    meta = VideoMeta(width=width, height=height, fps=Fraction(fps, 1), frame_count=100)
    return TimeBase(meta)


def test_build_points_marks_labels_and_filtering():
    ts = _track_set()
    display = DisplaySettings(
        particle_colors=["#00FF00", "#FF0000"],
        mark_colors=["#0000FF"],
        show_trajectories=False,
        trail_mode="all",
    )
    dl = build_display_list(ts, 3, display, Calibration(), _timebase(), ViewState(selected_ids=frozenset({2})))
    points = [p for p in dl.primitives if isinstance(p, DrawPoint)]
    marks = [p for p in dl.primitives if isinstance(p, DrawLabel) and p.text in {"1", "2", "3"}]
    labels = [p for p in dl.primitives if isinstance(p, DrawLabel) and p.text == "4"]
    assert [p.track_id for p in points] == [1, 2, 3]
    # (track_id-1)%2: id1 green, id2 red, id3 green
    assert [p.fill for p in points] == ["#00FF00", "#FF0000", "#00FF00"]
    assert [p.selected for p in points] == [False, True, False]
    assert len(marks) == 3
    assert all(m.color == "#0000FF" for m in marks)
    assert len(labels) == 1
    assert (labels[0].x, labels[0].y) == (0.0, 0.0)
    assert labels[0].anchor == "left_top"
    assert dl.frame_index == 3 and dl.image_width == 100 and dl.image_height == 80
    assert dl.build_revision == ts.revision

    # Filter by IDs
    filtered = build_display_list(
        ts, 3, display, Calibration(), _timebase(), ViewState(filter_ids=frozenset({1}))
    )
    assert [p.track_id for p in filtered.primitives if isinstance(p, DrawPoint)] == [1]
    # Empty filter means no particles at all
    none = build_display_list(
        ts, 3, display, Calibration(), _timebase(), ViewState(filter_ids=frozenset())
    )
    assert not any(isinstance(p, DrawPoint) for p in none.primitives)
    assert not any(isinstance(p, DrawLabel) and p.text in {"1", "2", "3"} for p in none.primitives)
    # Frame label is still present when filtering removes everything
    assert any(isinstance(p, DrawLabel) and p.text == "4" for p in none.primitives)


def test_mark_color_follow_particle_and_edge_avoidance():
    ts = _track_set()
    display = DisplaySettings(
        show_trajectories=False,
        show_frame_label=False,
        particle_colors=["#112233"],
        mark_colors=["#445566"],
        same_mark_color_with_particle=True,
    )
    dl = build_display_list(ts, 3, display, Calibration(), _timebase(), ViewState())
    marks = [p for p in dl.primitives if isinstance(p, DrawLabel) and p.text.isdigit()]
    assert all(m.color == "#112233" for m in marks)
    # near top-left boundary (track 1 at 30,0; track 2 at 25,10; track 3 at 60,60)
    t4 = Track(4, [0], [2.0], [2.0])
    ts2 = TrackSet.from_tracks([t4], next_id=5)
    dl2 = build_display_list(ts2, 0, display, Calibration(), _timebase(), ViewState())
    mark = next(p for p in dl2.primitives if isinstance(p, DrawLabel) and p.text == "4")
    point = next(p for p in dl2.primitives if isinstance(p, DrawPoint))
    assert mark.x > point.x and mark.y > point.y

    # hide particle but keep mark
    display2 = display.model_copy(update={"show_particles": False})
    dl3 = build_display_list(ts2, 0, display2, Calibration(), _timebase(), ViewState())
    assert not any(isinstance(p, DrawPoint) for p in dl3.primitives)
    assert any(isinstance(p, DrawLabel) and p.text == "4" for p in dl3.primitives)


def test_trajectory_windows_all_and_last_n():
    ts = _track_set()
    base = dict(show_particles=False, show_marks=False, show_frame_label=False)
    display = DisplaySettings(**base, trail_mode="last_n_frames", trail_n_frames=2)
    dl = build_display_list(ts, 3, display, Calibration(), _timebase(), ViewState())
    polys = {p.track_id: p for p in dl.primitives if isinstance(p, DrawPolyline)}
    # window threshold = 3-2+1 = 2: tracks 1 & 2 have frames [2,3]; track 3 only frame 3
    assert list(polys.keys()) == [1, 2]
    assert [list(poly.points) for poly in polys.values()] == [
        [(20.0, 0.0), (30.0, 0.0)],
        [(15.0, 10.0), (25.0, 10.0)],
    ]
    # n=3 includes frame 1 for tracks 1/2, track 3 still only one point in window
    display3 = DisplaySettings(**base, trail_mode="last_n_frames", trail_n_frames=3)
    dl3 = build_display_list(ts, 3, display3, Calibration(), _timebase(), ViewState())
    polys3 = {p.track_id: p for p in dl3.primitives if isinstance(p, DrawPolyline)}
    assert sorted(polys3) == [1, 2]
    assert len(polys3[1].points) == 3
    # all mode: tracks 1,2,3 have >=2 points; track 4 absent at frame 3 so never drawn
    display_all = DisplaySettings(**base, trail_mode="all", same_trajectory_color_with_particle=False)
    dl_all = build_display_list(ts, 3, display_all, Calibration(), _timebase(), ViewState())
    polys_all = {p.track_id: p for p in dl_all.primitives if isinstance(p, DrawPolyline)}
    assert sorted(polys_all) == [1, 2, 3]
    assert len(polys_all[1].points) == 4
    assert len(polys_all[3].points) == 2
    assert all(p.color == "#0000FF" for p in polys_all.values())
    # trajectory color same as particle / separate
    display_sep = DisplaySettings(
        **base,
        trail_mode="all",
        same_trajectory_color_with_particle=False,
        trajectory_colors=["#FF8000", "#123456"],
    )
    dl_sep = build_display_list(ts, 3, display_sep, Calibration(), _timebase(), ViewState())
    polys_sep = {p.track_id: p for p in dl_sep.primitives if isinstance(p, DrawPolyline)}
    assert polys_sep[1].color == "#FF8000" and polys_sep[2].color == "#123456"


def test_speed_gradient_colors_and_units():
    # frame 0 -> frame 10 at 10 fps: dt=1s; 5px movement -> 5 um/s (px_per_um=1)
    track = Track(1, [0, 10], [0.0, 5.0], [0.0, 0.0])
    ts = TrackSet.from_tracks([track], next_id=2)
    display = DisplaySettings(
        show_particles=False,
        show_marks=False,
        show_frame_label=False,
        trail_mode="all",
        trajectory_color_with_speed=True,
        speed_units="um",
        speed_gradient=[
            GradientStop(pos=0.0, color="#0000FF"),
            GradientStop(pos=1.0, color="#FF0000"),
        ],
        min_color_speed=0.0,
        max_color_speed=10.0,
    )
    dl = build_display_list(ts, 10, display, Calibration(px_per_um=1.0), _timebase(100, 80, 10), ViewState())
    poly = next(p for p in dl.primitives if isinstance(p, DrawPolyline))
    assert poly.colors is not None and len(poly.colors) == 1
    assert poly.colors[0] == interpolate_gradient(display.speed_gradient, 0.5)
    assert poly.colors[0] == "#800080"

    # calibration changes speed interpretation in µm mode
    display_cal = display.model_copy(update={"speed_units": "um", "min_color_speed": 0.0, "max_color_speed": 10.0})
    dl_cal = build_display_list(
        ts, 10, display_cal, Calibration(px_per_um=5.0), _timebase(100, 80, 10), ViewState()
    )
    poly_cal = next(p for p in dl_cal.primitives if isinstance(p, DrawPolyline))
    # 5px/5 = 1 um/s -> t=0.1
    assert poly_cal.colors[0] == interpolate_gradient(display.speed_gradient, 0.1)

    # px mode ignores calibration scale
    display_px = display.model_copy(update={"speed_units": "px"})
    dl_px = build_display_list(
        ts, 10, display_px, Calibration(px_per_um=5.0), _timebase(100, 80, 10), ViewState()
    )
    poly_px = next(p for p in dl_px.primitives if isinstance(p, DrawPolyline))
    assert poly_px.colors[0] == "#800080"

    # threshold endpoints clamp
    display_low = display.model_copy(update={"max_color_speed": 1.0, "min_color_speed": 0.0})
    dl_low = build_display_list(ts, 10, display_low, Calibration(px_per_um=1.0), _timebase(), ViewState())
    poly_low = next(p for p in dl_low.primitives if isinstance(p, DrawPolyline))
    assert poly_low.colors[0] == "#FF0000"


def test_frame_label_positions_and_color_cycle():
    ts = TrackSet()
    display = DisplaySettings(
        show_particles=False,
        show_marks=False,
        show_trajectories=False,
        show_frame_label=True,
        frame_label_colors=["#0000FF", "#FF0000"],
        frame_label_size_pt=12,
        frame_label_font="Arial",
    )
    for pos in ("left_top", "left_bottom", "right_top", "right_bottom"):
        d = display.model_copy(update={"frame_label_pos": pos})
        dl = build_display_list(ts, 3, d, Calibration(), _timebase(120, 80), ViewState())
        label = next(p for p in dl.primitives if isinstance(p, DrawLabel))
        assert label.text == "4"
        assert label.color == "#FF0000"  # frame_index % 2 = 1
        assert label.font_size_pt == 12 and label.font_family == "Arial"
        assert label.anchor == pos
        expected = {
            "left_top": (0.0, 0.0),
            "left_bottom": (0.0, 80.0),
            "right_top": (120.0, 0.0),
            "right_bottom": (120.0, 80.0),
        }[pos]
        assert (label.x, label.y) == expected
    d = display.model_copy(update={"show_frame_label": False})
    dl = build_display_list(ts, 3, d, Calibration(), _timebase(), ViewState())
    assert not dl.primitives


def test_scale_bar_and_layout_helpers():
    assert estimate_text_size("12", 10) == (14.4, 12.0)
    assert nice_number(1.0) == 1.0
    assert nice_number(1.9) == 1.0
    assert nice_number(2.5) == 2.0
    assert nice_number(7.9) == 5.0
    assert nice_number(99.0) == 50.0
    assert nice_scale_bar_length(100.0) == (100.0, "100 px")
    assert nice_scale_bar_length(15.0) == (10.0, "10 px")
    length, label = nice_scale_bar_length(15.0, px_per_um=2.0)
    assert length == pytest.approx(10.0) and label == "5 µm"
    length, label = nice_scale_bar_length(150.0, px_per_um=2.0)
    assert length == pytest.approx(100.0) and label == "50 µm"

    ts = TrackSet()
    display = DisplaySettings(
        show_particles=False,
        show_marks=False,
        show_trajectories=False,
        show_frame_label=False,
        show_scale_bar=True,
        scale_bar_color="#00FF00",
        scale_bar_font_size_pt=10,
    )
    dl = build_display_list(ts, 0, display, Calibration(px_per_um=2.0), _timebase(100, 80), ViewState())
    bar = next(p for p in dl.primitives if isinstance(p, DrawScaleBar))
    assert bar.length_px == pytest.approx(10.0)
    assert bar.label == "5 µm"
    assert bar.x == 12.0 and bar.y == pytest.approx(80.0 - 12.0 - 4.0)
    assert bar.color == "#00FF00"
    dl_px = build_display_list(ts, 0, display, Calibration(), _timebase(100, 80), ViewState())
    bar_px = next(p for p in dl_px.primitives if isinstance(p, DrawScaleBar))
    assert bar_px.label.endswith("px")
    dl_hidden = build_display_list(
        ts, 0, display.model_copy(update={"show_scale_bar": False}), Calibration(px_per_um=2.0), _timebase(), ViewState()
    )
    assert not any(isinstance(p, DrawScaleBar) for p in dl_hidden.primitives)


def test_hex_and_gradient_utilities():
    assert hex_to_rgba("#FF8000") == (255, 128, 0, 255)
    assert hex_to_rgba("#80FF8000") == (255, 128, 0, 128)
    assert rgba_to_hex(255, 128, 0) == "#FF8000"
    assert rgba_to_hex(255, 128, 0, 128) == "#80FF8000"
    assert hex_to_rgb("#010203") == (1, 2, 3)
    assert rgb_to_hex(1, 2, 3) == "#010203"
    with pytest.raises(ValueError):
        hex_to_rgba("bad")
    with pytest.raises(ValueError):
        hex_to_rgba("#123")

    stops = [GradientStop(pos=1.0, color="#FF0000"), GradientStop(pos=0.0, color="#0000FF")]
    assert interpolate_gradient(stops, -1.0) == "#0000FF"
    assert interpolate_gradient(stops, 2.0) == "#FF0000"
    assert interpolate_gradient(stops, 0.5) == "#800080"
    multi = default_speed_gradient()
    assert interpolate_gradient(multi, 0.0) == "#0000FF"
    assert interpolate_gradient(multi, 0.5) == "#00FF00"
    assert interpolate_gradient(multi, 1.0) == "#FF0000"
    with pytest.raises(ValueError):
        interpolate_gradient([], 0.5)


def test_display_settings_scale_bar_fields_roundtrip():
    d = DisplaySettings(show_scale_bar=True, scale_bar_color="#123456", scale_bar_font_size_pt=14)
    restored = DisplaySettings.model_validate_json(d.model_dump_json())
    assert restored == d
    assert restored.scale_bar_color == "#123456" and restored.scale_bar_font_size_pt == 14


def test_display_list_build_is_deterministic_and_cache_revision():
    ts = _track_set()
    display = DisplaySettings(trail_mode="all")
    dl1 = build_display_list(ts, 2, display, Calibration(px_per_um=2.0), _timebase(), ViewState())
    dl2 = build_display_list(ts, 2, display, Calibration(px_per_um=2.0), _timebase(), ViewState())
    assert dl1 == dl2
    ts.add_track([0, 2], [1, 2], [3, 4])
    dl3 = build_display_list(ts, 2, display, Calibration(px_per_um=2.0), _timebase(), ViewState())
    assert dl3.build_revision == ts.revision
    assert dl3.build_revision != dl1.build_revision
