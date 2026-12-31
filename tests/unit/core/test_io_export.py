import csv
import json
import threading
from fractions import Fraction

import pytest

from qtracker.core.errors import ExportError, OperationCancelled
from qtracker.core.io import (
    DataExportFormat,
    DataExportOptions,
    export_metrics_data,
    xlsx_available,
)
from qtracker.core.models import Calibration, FrameRange, Track, TrackSet, VideoMeta
from qtracker.core.timebase import TimeBase


class FakeTask:
    def __init__(self, cancel=False):
        self.cancel_event = threading.Event()
        if cancel:
            self.cancel_event.set()
        self.progress = []
        self.messages = []

    def check_cancelled(self):
        if self.cancel_event.is_set():
            raise OperationCancelled("cancelled")

    def report(self, progress, message=""):
        self.progress.append(progress)
        self.messages.append(message)


def _data():
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=10)
    tb = TimeBase(meta)
    ts = TrackSet.from_tracks(
        [
            Track(1, [0, 1, 2], [0.0, 10.0, 20.0], [0.0, 0.0, 0.0]),
            Track(2, [1, 2], [50.0, 50.0], [10.0, 10.0]),
        ],
        next_id=3,
    )
    return ts, tb


def test_csv_export_units_subset_and_bom(tmp_path):
    ts, tb = _data()
    out = tmp_path / "data.csv"
    result = export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(px_per_um=2.0),
        options=DataExportOptions(output_path=out, fmt=DataExportFormat.CSV, track_ids=(2,)),
    )
    assert result.frames if False else result.observations_written == 2
    assert result.tracks_written == 1
    assert result.output_path == out and out.exists()
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    rows = list(csv.reader(text.splitlines()))
    header = rows[0]
    assert header[:6] == ["track_id", "frame", "time_s", "x_px", "y_px", "x_um"]
    assert "y_um" in header and "distance_um" in header and "speed_um_s" in header
    assert len(rows) == 1 + 2
    assert rows[1][0] == "2" and rows[1][1] == "2"  # 1-based frame
    assert float(rows[1][3]) == pytest.approx(50.0)
    assert float(rows[1][5]) == pytest.approx(25.0)  # px / 2.0

    # uncalibrated uses px units and blank NaN cells
    out2 = tmp_path / "px.csv"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(output_path=out2, fmt="csv"),
    )
    rows2 = list(csv.reader(out2.read_text(encoding="utf-8-sig").splitlines()))
    assert "x_px" in rows2[0] and "speed_px_s" in rows2[0]
    # first observation has no speed/distance -> empty strings
    header2 = rows2[0]
    assert rows2[1][header2.index("speed_px_s")] == ""
    assert rows2[1][header2.index("distance_px")] == ""


def test_json_export_structure_and_summary_toggle(tmp_path):
    ts, tb = _data()
    out = tmp_path / "data.json"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(output_path=out, fmt=DataExportFormat.JSON, include_summary=True),
    )
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["units"] == {"space": "px", "speed": "px/s", "distance": "px"}
    assert payload["calibration"]["fps_num"] == 10 and payload["calibration"]["fps_den"] == 1
    assert len(payload["tracks"]) == 2
    assert payload["tracks"][0]["track_id"] == 1
    assert len(payload["tracks"][0]["observations"]) == 3
    assert payload["tracks"][0]["observations"][0]["frame"] == 1
    assert "summary" in payload["tracks"][0]
    assert payload["tracks"][0]["summary"]["n_obs"] == 3

    out2 = tmp_path / "nosummary.json"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(output_path=out2, fmt="json", include_summary=False),
    )
    payload2 = json.loads(out2.read_text(encoding="utf-8"))
    assert "summary" not in payload2["tracks"][0]


def test_xlsx_missing_dependency_and_available_export(tmp_path, monkeypatch):
    ts, tb = _data()
    out = tmp_path / "data.xlsx"
    options = DataExportOptions(output_path=out, fmt=DataExportFormat.XLSX)
    if xlsx_available():
        result = export_metrics_data(FakeTask(), track_set=ts, timebase=tb, calibration=Calibration(), options=options)
        assert result.observations_written == 5 and out.exists() and out.stat().st_size > 0
    else:
        with pytest.raises(ExportError) as info:
            export_metrics_data(FakeTask(), track_set=ts, timebase=tb, calibration=Calibration(), options=options)
        assert "openpyxl" in str(info.value)
        assert not out.exists()
        assert not (tmp_path / ".part-data.xlsx").exists()


def test_export_cancel_and_atomic_cleanup(tmp_path):
    ts, tb = _data()
    out = tmp_path / "cancel.csv"
    with pytest.raises(OperationCancelled):
        export_metrics_data(
            FakeTask(cancel=True),
            track_set=ts,
            timebase=tb,
            calibration=Calibration(),
            options=DataExportOptions(output_path=out, fmt=DataExportFormat.CSV),
        )
    assert not out.exists() and not (tmp_path / ".part-cancel.csv").exists()
    with pytest.raises(ExportError):
        export_metrics_data(
            FakeTask(),
            track_set=ts,
            timebase=tb,
            calibration=Calibration(),
            options=DataExportOptions(output_path=tmp_path / "missing" / "out.csv", fmt="csv"),
        )
    with pytest.raises(ExportError):
        DataExportOptions(output_path=out, fmt="bad")


def test_motion_stats_and_smoothed_speed_export_extension(tmp_path):
    ts, tb = _data()
    out_json = tmp_path / "motion.json"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(
            output_path=out_json,
            fmt="json",
            include_motion_stats=True,
            include_smoothed_speed=True,
        ),
    )
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert "motion" in payload and "msd" in payload["motion"]
    out_csv = tmp_path / "motion.csv"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(
            output_path=out_csv,
            fmt="csv",
            include_smoothed_speed=True,
        ),
    )
    rows = list(csv.reader(out_csv.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0][-1] == "speed_smoothed_px_s"
    assert len(rows[0]) == 14


def test_qc_export_extension(tmp_path):
    ts, tb = _data()
    out = tmp_path / "qc.json"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(
            output_path=out,
            fmt="json",
            include_qc=True,
            detection_counts={"rejected_area": 3, "rejected_too_small": 2},
            autotune_score=0.75,
        ),
    )
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["qc"]["observation_count"] == 5
    assert payload["qc"]["rejected_area"] == 3
    assert payload["qc"]["autotune_score"] == 0.75


def test_data_export_filters_by_frame_range(tmp_path):
    ts, tb = _data()
    out = tmp_path / "range.csv"
    result = export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(
            output_path=out,
            fmt="csv",
            frame_range=FrameRange(1, 3),
        ),
    )
    assert result.tracks_written == 2
    assert result.observations_written == 4
    rows = list(csv.reader(out.read_text(encoding="utf-8-sig").splitlines()))
    frames = [int(row[1]) for row in rows[1:]]
    assert sorted(frames) == [2, 2, 3, 3]
    out_json = tmp_path / "range.json"
    export_metrics_data(
        FakeTask(),
        track_set=ts,
        timebase=tb,
        calibration=Calibration(),
        options=DataExportOptions(output_path=out_json, fmt="json", frame_range=FrameRange(0, 2)),
    )
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["frame_range"] == [1, 2]
    observations = [obs for t in payload["tracks"] for obs in t["observations"]]
    assert all(obs["frame"] <= 2 for obs in observations)
    assert observations[0]["speed"] is None
    if xlsx_available():
        out_xlsx = tmp_path / "range.xlsx"
        result = export_metrics_data(
            FakeTask(),
            track_set=ts,
            timebase=tb,
            calibration=Calibration(),
            options=DataExportOptions(output_path=out_xlsx, fmt=DataExportFormat.XLSX, frame_range=FrameRange(1, 3)),
        )
        assert result.tracks_written == 2 and result.observations_written == 4
