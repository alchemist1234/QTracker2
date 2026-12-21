import json
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from qtracker.core.errors import (
    CoreValidationError,
    ProjectCorruptError,
    ProjectError,
    ProjectVersionError,
)
from qtracker.core.models import Calibration, FrameRange, ROI, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams, DisplaySettings
from qtracker.core.project import (
    ProjectData,
    SourceStatus,
    autosave_path,
    load_project,
    locate_source,
    migrate_json_schema,
    save_project,
    source_fingerprint,
    write_autosave,
)
from tests.fixtures.synthetic_tracks import random_track_set
from tests.fixtures.video_factory import make_av_video, make_video


def _make_data(tmp_path: Path, *, with_source: bool = True):
    if with_source:
        video = make_video(tmp_path / "clip.avi", width=64, height=48, frame_count=6, fps=10)
    else:
        video = None
    meta = VideoMeta(
        width=64,
        height=48,
        fps=Fraction(10, 1),
        frame_count=6,
        codec="mjpeg",
        pixel_format="yuvj420p",
        bit_depth=8,
        duration_s=0.6,
    )
    tracks = random_track_set(seed=7, n_tracks=5, n_frames=12, gap_ratio=0.2)
    params = AnalysisParams(
        detection=DetectionParams(mode=DetectionMode.GRADIENT, threshold=175),
        roi=ROI(1, 2, 30, 20),
        frame_range=FrameRange(0, 6),
    )
    data = ProjectData(
        source_meta=meta,
        source_path=video,
        frame_range=FrameRange(0, 6),
        analysis_roi=ROI(1, 2, 30, 20),
        export_roi=ROI(2, 3, 40, 30),
        params=params,
        calibration=Calibration(px_per_um=2.5, fps_override=Fraction(25, 1), note="test"),
        display=DisplaySettings(show_scale_bar=True, trail_mode="last_n_frames", trail_n_frames=12),
        tracks=tracks,
    )
    return data, video


def _assert_tracksets_equal(a: TrackSet, b: TrackSet):
    assert a.ids() == b.ids()
    assert a.next_id == b.next_id
    for tid in a.ids():
        ta, tb = a.get(tid), b.get(tid)
        assert np.array_equal(ta.frames, tb.frames)
        assert np.array_equal(ta.xs, tb.xs)
        assert np.array_equal(ta.ys, tb.ys)
        assert np.array_equal(ta.sources, tb.sources)


def _rewrite_zip(source: Path, target: Path, *, mutate_manifest=None, mutate_npz=None, drop=None):
    with zipfile.ZipFile(source) as zin, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if drop and info.filename in drop:
                continue
            data = zin.read(info.filename)
            if info.filename == "project.json" and mutate_manifest is not None:
                obj = json.loads(data.decode("utf-8"))
                mutate_manifest(obj)
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            if info.filename == "tracks.npz" and mutate_npz is not None:
                data = mutate_npz(data)
            zout.writestr(info, data)


def test_save_load_roundtrip(tmp_path):
    data, video = _make_data(tmp_path)
    project_path = tmp_path / "project.qtrk"
    thumbnail = b"\x89PNG\r\n\x1a\nfake-thumbnail"
    save_project(
        project_path,
        data,
        app_version="3.1.0",
        thumbnail_png=thumbnail,
        ui_state={"current_frame": 3, "selection": [1, 2]},
    )
    assert project_path.exists()

    loaded = load_project(project_path)
    assert loaded.project_path == project_path
    assert loaded.source_status == SourceStatus.OK
    assert loaded.source_path == video.resolve()
    assert loaded.source_message
    assert loaded.thumbnail_png == thumbnail
    assert loaded.ui_state == {"current_frame": 3, "selection": [1, 2]}
    assert loaded.warnings == []

    manifest = loaded.manifest
    assert manifest.schema_version == 1
    assert manifest.app_version == "3.1.0"
    assert manifest.created_at.endswith("Z") and manifest.updated_at.endswith("Z")
    assert manifest.tracks.track_count == len(data.tracks)
    assert manifest.tracks.observation_count == data.tracks.all_observation_count()
    assert manifest.tracks.next_id == data.tracks.next_id
    assert manifest.tracks.encoding == "csr-v1"

    out = loaded.data
    assert out.source_meta == data.source_meta
    assert out.frame_range == data.frame_range
    assert out.analysis_roi == data.analysis_roi
    assert out.export_roi == data.export_roi
    expected_params = data.params.model_copy(
        update={"roi": data.analysis_roi, "frame_range": data.frame_range}
    )
    assert out.params == expected_params
    assert out.calibration == data.calibration
    assert out.display == data.display
    _assert_tracksets_equal(out.tracks, data.tracks)
    out.tracks.validate()

    # created_at preserved on second save, manifest updates counts
    created_at = manifest.created_at
    save_project(project_path, data, app_version="3.1.0")
    again = load_project(project_path)
    assert again.manifest.created_at == created_at
    assert again.ui_state is None
    assert again.thumbnail_png is None


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.update(analysis=None),
        lambda d: d.update(window_geometry=1),
        lambda d: d.update(unknown_field="x"),
        lambda d: d["source"].update(fingerprint="not-a-fingerprint"),
        lambda d: d["source"]["meta"].update(rotation=45),
        lambda d: d.update(schema_version=1, frame_range=[5, 2]),
    ],
)
def test_corrupt_manifest_fields_raise(tmp_path, mutator):
    data, _ = _make_data(tmp_path)
    valid = tmp_path / "valid.qtrk"
    save_project(valid, data, app_version="3.1.0")
    bad = tmp_path / "bad.qtrk"
    _rewrite_zip(valid, bad, mutate_manifest=mutator)
    with pytest.raises(ProjectCorruptError):
        load_project(bad)


def test_project_file_errors(tmp_path):
    data, _ = _make_data(tmp_path)
    valid = tmp_path / "valid.qtrk"
    save_project(valid, data, app_version="3.1.0")

    with pytest.raises(ProjectError):
        load_project(tmp_path / "missing.qtrk")

    non_zip = tmp_path / "nonzip.qtrk"
    non_zip.write_text("not a zip", encoding="utf-8")
    with pytest.raises(ProjectCorruptError):
        load_project(non_zip)

    missing_json = tmp_path / "nojson.qtrk"
    _rewrite_zip(valid, missing_json, drop={"project.json"})
    with pytest.raises(ProjectCorruptError):
        load_project(missing_json)

    missing_tracks = tmp_path / "notracks.qtrk"
    _rewrite_zip(valid, missing_tracks, drop={"tracks.npz"})
    with pytest.raises(ProjectCorruptError):
        load_project(missing_tracks)

    bad_json = tmp_path / "badjson.qtrk"
    with zipfile.ZipFile(valid) as zin, zipfile.ZipFile(bad_json, "w") as zout:
        for info in zin.infolist():
            content = zin.read(info.filename)
            if info.filename == "project.json":
                content = b"{broken-json"
            zout.writestr(info, content)
    with pytest.raises(ProjectCorruptError):
        load_project(bad_json)

    future = tmp_path / "future.qtrk"
    _rewrite_zip(valid, future, mutate_manifest=lambda d: d.update(schema_version=2))
    with pytest.raises(ProjectVersionError):
        load_project(future)

    invalid_calibration = tmp_path / "badcal.qtrk"
    _rewrite_zip(
        valid,
        invalid_calibration,
        mutate_manifest=lambda d: d.update(calibration={"px_per_um": -1.0, "fps_override": None, "note": ""}),
    )
    with pytest.raises(ProjectCorruptError):
        load_project(invalid_calibration)

    out_of_range = tmp_path / "badrange.qtrk"
    _rewrite_zip(
        valid,
        out_of_range,
        mutate_manifest=lambda d: d.update(frame_range=[0, 9999]),
    )
    with pytest.raises(ProjectCorruptError):
        load_project(out_of_range)

    def corrupt_npz(npz_bytes: bytes) -> bytes:
        import io

        with np.load(io.BytesIO(npz_bytes), allow_pickle=False) as npz:
            arrays = {key: npz[key].copy() for key in npz.files}
        arrays["offsets"] = arrays["offsets"].astype(np.int32)
        import io as _io

        buf = _io.BytesIO()
        np.savez(buf, **arrays)
        return buf.getvalue()

    bad_tracks = tmp_path / "badtracks.qtrk"
    _rewrite_zip(valid, bad_tracks, mutate_npz=corrupt_npz)
    with pytest.raises(ProjectCorruptError):
        load_project(bad_tracks)

    missing_array = tmp_path / "missingarray.qtrk"

    def drop_xs(npz_bytes: bytes) -> bytes:
        import io

        with np.load(io.BytesIO(npz_bytes), allow_pickle=False) as npz:
            arrays = {key: npz[key].copy() for key in npz.files if key != "xs"}
        buf = io.BytesIO()
        np.savez(buf, **arrays)
        return buf.getvalue()

    _rewrite_zip(valid, missing_array, mutate_npz=drop_xs)
    with pytest.raises(ProjectCorruptError):
        load_project(missing_array)


def test_empty_project_roundtrip(tmp_path):
    data, _ = _make_data(tmp_path, with_source=False)
    data = ProjectData(
        source_meta=data.source_meta,
        source_path=None,
        frame_range=None,
        analysis_roi=None,
        export_roi=None,
        params=AnalysisParams(),
        calibration=Calibration(),
        display=DisplaySettings(),
        tracks=TrackSet(),
    )
    path = tmp_path / "empty.qtrk"
    save_project(path, data, app_version="3.1.0")
    loaded = load_project(path)
    assert loaded.source_status == SourceStatus.MISSING
    assert loaded.source_path is None
    assert loaded.data.source_path is None
    assert len(loaded.data.tracks) == 0
    assert loaded.data.tracks.next_id == 1
    assert loaded.data.params == AnalysisParams()
    assert loaded.manifest.tracks.observation_count == 0


def test_atomic_save_keeps_old_target(tmp_path, monkeypatch):
    data, _ = _make_data(tmp_path)
    target = tmp_path / "project.qtrk"
    save_project(target, data, app_version="3.1.0")
    original_bytes = target.read_bytes()

    def fail_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("qtracker.core.project.store.os.replace", fail_replace)
    changed = data.params.model_copy(update={"detection": data.params.detection.model_copy(update={"threshold": 99})})
    with pytest.raises(OSError):
        save_project(
            target,
            ProjectData(
                source_meta=data.source_meta,
                source_path=data.source_path,
                frame_range=data.frame_range,
                analysis_roi=data.analysis_roi,
                export_roi=data.export_roi,
                params=changed,
                calibration=data.calibration,
                display=data.display,
                tracks=data.tracks,
            ),
            app_version="3.1.0",
        )
    assert target.read_bytes() == original_bytes
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".qtrk-tmp-")]
    assert leftovers == []

    # Validation failure before temp creation also leaves target unchanged
    bad_data = ProjectData(
        source_meta=data.source_meta,
        source_path=data.source_path,
        frame_range=data.frame_range,
        analysis_roi=ROI(60, 40, 20, 20),  # outside 64x48 video
        export_roi=data.export_roi,
        params=data.params,
        calibration=data.calibration,
        display=data.display,
        tracks=data.tracks,
    )
    monkeypatch.undo()
    with pytest.raises(CoreValidationError):
        save_project(target, bad_data, app_version="3.1.0")
    assert target.read_bytes() == original_bytes


def test_source_relocation_statuses(tmp_path):
    source_dir = tmp_path / "original"
    source_dir.mkdir()
    video = make_video(source_dir / "clip.avi", width=64, height=48, frame_count=4, fps=10)
    data, _ = _make_data(tmp_path)
    data = ProjectData(
        source_meta=data.source_meta,
        source_path=video,
        frame_range=data.frame_range,
        analysis_roi=data.analysis_roi,
        export_roi=data.export_roi,
        params=data.params,
        calibration=data.calibration,
        display=data.display,
        tracks=data.tracks,
    )
    project_path = tmp_path / "project.qtrk"
    save_project(project_path, data, app_version="3.1.0")
    # Remove the unrelated fixture video created by _make_data in the project dir
    unused = tmp_path / "clip.avi"
    if unused.exists():
        unused.unlink()

    # Move video to another directory -> RELOCATED via extra_search_dirs
    moved_dir = tmp_path / "moved"
    moved_dir.mkdir()
    moved_video = moved_dir / "renamed_clip.avi"
    video.replace(moved_video)
    loaded = load_project(project_path, extra_search_dirs=[moved_dir])
    # filename changed, so search by name fails -> MISSING unless same filename
    assert loaded.source_status == SourceStatus.MISSING
    same_name = moved_dir / "clip.avi"
    moved_video.replace(same_name)
    loaded = load_project(project_path, extra_search_dirs=[moved_dir])
    assert loaded.source_status == SourceStatus.RELOCATED
    assert loaded.source_path == same_name.resolve()
    assert loaded.data.source_path == same_name.resolve()
    assert loaded.data.tracks.ids() == data.tracks.ids()

    # locate_source=False skips search fallback
    no_search = load_project(project_path, extra_search_dirs=[moved_dir], locate_source=False)
    assert no_search.source_status == SourceStatus.MISSING
    assert no_search.source_path is None

    # Missing everywhere
    same_name.unlink()
    loaded_missing = load_project(project_path)
    assert loaded_missing.source_status == SourceStatus.MISSING
    assert loaded_missing.source_path is None
    assert loaded_missing.data.tracks.ids() == data.tracks.ids()

    # Put a different file at the original path -> MISMATCH (not auto accepted)
    original_again = source_dir / "clip.avi"
    original_again.write_bytes(b"different content")
    loaded_mismatch = load_project(project_path)
    assert loaded_mismatch.source_status == SourceStatus.MISMATCH
    assert loaded_mismatch.source_path == original_again.resolve()
    assert loaded_mismatch.source_message
    _assert_tracksets_equal(loaded_mismatch.data.tracks, data.tracks)

    # Recreate identical video at original path -> OK
    video2 = make_video(tmp_path / "rebuilt.avi", width=64, height=48, frame_count=4, fps=10)
    original_again.write_bytes(video2.read_bytes())
    loaded_ok = load_project(project_path)
    assert loaded_ok.source_status == SourceStatus.OK
    assert loaded_ok.source_path == original_again.resolve()


def test_project_and_source_moved_together_stays_ok(tmp_path):
    original_dir = tmp_path / "bundle_orig"
    original_dir.mkdir()
    video = make_video(original_dir / "clip.avi", width=64, height=48, frame_count=4, fps=10)
    data, _ = _make_data(tmp_path)
    data = ProjectData(
        source_meta=data.source_meta,
        source_path=video,
        frame_range=data.frame_range,
        analysis_roi=data.analysis_roi,
        export_roi=data.export_roi,
        params=data.params,
        calibration=data.calibration,
        display=data.display,
        tracks=data.tracks,
    )
    project_path = original_dir / "project.qtrk"
    save_project(project_path, data, app_version="3.1.0")
    new_dir = tmp_path / "bundle_new"
    original_dir.replace(new_dir)
    loaded = load_project(new_dir / "project.qtrk")
    assert loaded.source_status == SourceStatus.OK
    assert loaded.source_path == (new_dir / "clip.avi").resolve()


def test_ui_field_sanitized(tmp_path):
    data, _ = _make_data(tmp_path)
    valid = tmp_path / "valid.qtrk"
    save_project(valid, data, app_version="3.1.0", ui_state={"current_frame": 2, "selection": [1, 3]})
    broken_ui = tmp_path / "broken_ui.qtrk"
    _rewrite_zip(
        valid,
        broken_ui,
        mutate_manifest=lambda d: d.update(ui={"current_frame": -1, "selection": "bad", "extra": 1}),
    )
    loaded = load_project(broken_ui)
    assert loaded.ui_state is None
    assert any("ui." in warning for warning in loaded.warnings)

    partial_ui = tmp_path / "partial_ui.qtrk"
    _rewrite_zip(
        valid,
        partial_ui,
        mutate_manifest=lambda d: d.update(ui={"current_frame": 4, "selection": [1, -2]}),
    )
    loaded = load_project(partial_ui)
    assert loaded.ui_state == {"current_frame": 4}
    assert any("selection" in warning for warning in loaded.warnings)

    non_dict_ui = tmp_path / "nondict_ui.qtrk"
    _rewrite_zip(valid, non_dict_ui, mutate_manifest=lambda d: d.update(ui="bad"))
    loaded = load_project(non_dict_ui)
    assert loaded.ui_state is None
    assert loaded.warnings


def test_autosave_helpers_and_fingerprint(tmp_path):
    data, video = _make_data(tmp_path)
    autosave_dir = tmp_path / "autosave"
    p = autosave_path(autosave_dir, tmp_path / "project.qtrk")
    assert autosave_path(autosave_dir, tmp_path / "project.qtrk") == p
    assert autosave_path(autosave_dir, tmp_path / "other.qtrk") != p
    assert p.suffix == ".qtrk"
    untitled = autosave_path(autosave_dir, session_id="session/with spaces:1")
    assert untitled.name.startswith("untitled-") and untitled.suffix == ".qtrk"
    assert "/" not in untitled.name and " " not in untitled.name
    generated = autosave_path(autosave_dir)
    assert generated.name.startswith("untitled-")

    written = write_autosave(
        autosave_dir,
        data,
        app_version="3.1.0",
        project_path=tmp_path / "project.qtrk",
        ui_state={"current_frame": 1},
    )
    assert written.exists()
    loaded = load_project(written)
    assert loaded.ui_state == {"current_frame": 1}
    _assert_tracksets_equal(loaded.data.tracks, data.tracks)

    # Fingerprints
    small = tmp_path / "small.bin"
    small.write_bytes(b"abc")
    fp1 = source_fingerprint(small)
    assert fp1.startswith("sha256:") and len(fp1) == 7 + 64
    assert source_fingerprint(small) == fp1
    small.write_bytes(b"abd")
    assert source_fingerprint(small) != fp1

    large = tmp_path / "large.bin"
    payload = bytearray(2 * 1024 * 1024 + 123)
    large.write_bytes(payload)
    fp_large = source_fingerprint(large)
    payload[-1] = 1
    large.write_bytes(payload)
    fp_tail_changed = source_fingerprint(large)
    assert fp_tail_changed != fp_large
    payload[0] = 1
    large.write_bytes(payload)
    assert source_fingerprint(large) != fp_tail_changed
    assert source_fingerprint(large) == source_fingerprint(large)


def test_large_trackset_project_roundtrip(tmp_path):
    import io

    rng = np.random.default_rng(123)
    n_tracks = 150
    n_frames = 400
    tracks = []
    for track_id in range(1, n_tracks + 1):
        n_obs = int(rng.integers(50, n_frames + 1))
        frames = np.sort(rng.choice(n_frames, size=n_obs, replace=False)).astype(np.int32)
        xs = rng.uniform(0, 1000, size=n_obs).astype(np.float32)
        ys = rng.uniform(0, 800, size=n_obs).astype(np.float32)
        sources = rng.integers(0, 3, size=n_obs, dtype=np.uint8)
        from qtracker.core.models import Track

        tracks.append(Track(track_id, frames, xs, ys, sources))
    big_tracks = TrackSet.from_tracks(tracks, next_id=n_tracks + 1)
    assert big_tracks.all_observation_count() > 30_000

    data, _ = _make_data(tmp_path, with_source=False)
    data = ProjectData(
        source_meta=data.source_meta,
        source_path=None,
        frame_range=None,
        analysis_roi=None,
        export_roi=None,
        params=AnalysisParams(),
        calibration=Calibration(),
        display=DisplaySettings(),
        tracks=big_tracks,
    )
    path = tmp_path / "large.qtrk"
    save_project(path, data, app_version="3.1.0")
    loaded = load_project(path)
    assert len(loaded.data.tracks) == n_tracks
    assert loaded.data.tracks.all_observation_count() == big_tracks.all_observation_count()
    assert loaded.data.tracks.next_id == n_tracks + 1
    a = big_tracks.to_csr()
    b = loaded.data.tracks.to_csr()
    for key in a:
        assert a[key].dtype == b[key].dtype
        assert np.array_equal(a[key], b[key])
    # Ensure tracks.npz is stored uncompressed (ZIP_STORED)
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo("tracks.npz")
        assert info.compress_type == zipfile.ZIP_STORED


def test_migrate_json_schema_project(tmp_path):
    data, _ = _make_data(tmp_path)
    assert migrate_json_schema({"schema_version": 1}) == {"schema_version": 1}
    migrated = migrate_json_schema(
        {"schema_version": 1, "a": 1},
        {1: lambda d: {**d, "schema_version": 2, "b": 2}},
        target_version=2,
    )
    assert migrated == {"schema_version": 2, "a": 1, "b": 2}
    with pytest.raises(ProjectVersionError):
        migrate_json_schema({"schema_version": 3}, target_version=1)
    with pytest.raises(ProjectVersionError):
        migrate_json_schema({"schema_version": 1}, {}, target_version=2)
    with pytest.raises(ProjectVersionError):
        migrate_json_schema({"schema_version": 0})
    with pytest.raises(ProjectError):
        migrate_json_schema("not-a-dict")  # type: ignore[arg-type]
