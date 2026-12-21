"""Transitional application controller for track editing, selection and display list caching."""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable

from PySide6.QtCore import QObject, Signal

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import Calibration, ROI, TrackSet, VideoMeta
from qtracker.core.params import DisplaySettings
from qtracker.core.render import DisplayList, ViewState, build_display_list
from qtracker.core.timebase import TimeBase
from qtracker.core.tracking import edits as edit_ops


class TrackController(QObject):
    sig_tracks_changed = Signal()
    sig_frame_changed = Signal(int)
    sig_selection_changed = Signal(object)
    sig_display_changed = Signal()
    sig_roi_changed = Signal()
    sig_error = Signal(str)

    def __init__(self, display: DisplaySettings | None = None, parent: QObject | None = None):
        if isinstance(display, QObject) and parent is None and not isinstance(display, DisplaySettings):
            parent = display
            display = None
        super().__init__(parent)
        self.meta: VideoMeta | None = None
        self.track_set: TrackSet = TrackSet()
        self.current_frame: int = 0
        self.selection: frozenset[int] = frozenset()
        self.display: DisplaySettings = display if isinstance(display, DisplaySettings) else DisplaySettings()
        self.calibration: Calibration = Calibration()
        self.timebase: TimeBase | None = None
        self.analysis_roi: ROI | None = None
        self.export_roi: ROI | None = None
        self.filter_ids: frozenset[int] | None = None
        self.hover_id: int | None = None

        self._display_revision = 0
        self._selection_revision = 0
        self._filter_revision = 0
        self._cached_key = None
        self._cached_display_list: DisplayList | None = None

    # ----- helpers -------------------------------------------------------
    def _invalidate_display_cache(self) -> None:
        self._cached_key = None
        self._cached_display_list = None

    def _emit_error(self, exc: object) -> None:
        message = str(exc) or type(exc).__name__
        self.sig_error.emit(message)

    def _effective_timebase(self) -> TimeBase:
        if self.meta is not None:
            index = self.timebase.index if self.timebase is not None else None
            return TimeBase(
                self.meta,
                index=index,
                fps_override=self.calibration.fps_override,
            )
        if self.timebase is not None and self.timebase.fps > 0:
            return self.timebase
        if self.calibration.fps_override:
            return TimeBase(
                VideoMeta(width=1, height=1, fps=Fraction(self.calibration.fps_override), frame_count=None)
            )
        return TimeBase(VideoMeta(width=1, height=1, fps=Fraction(25, 1), frame_count=1))

    def next_particle_id(self) -> int:
        ids = self.track_set.ids()
        return (max(ids) if ids else 0) + 1

    # ----- state setters -------------------------------------------------
    def set_meta(self, meta: VideoMeta | None, timebase: TimeBase | None = None) -> None:
        old_meta = self.meta
        self.meta = meta
        if timebase is not None:
            self.timebase = timebase
        elif meta is not None and meta.fps > 0:
            self.timebase = TimeBase(meta, fps_override=self.calibration.fps_override)
        else:
            self.timebase = None
        size_changed = (
            old_meta is None
            or meta is None
            or old_meta.width != meta.width
            or old_meta.height != meta.height
        )
        if meta is not None and meta.frame_count is not None and meta.frame_count > 0:
            if self.current_frame >= meta.frame_count:
                self.current_frame = meta.frame_count - 1
            if self.current_frame < 0:
                self.current_frame = 0
        if size_changed:
            had_roi = self.analysis_roi is not None or self.export_roi is not None
            self.analysis_roi = None
            self.export_roi = None
            if had_roi:
                self.sig_roi_changed.emit()
        self._invalidate_display_cache()

    def set_track_set(self, track_set: TrackSet) -> None:
        if not isinstance(track_set, TrackSet):
            self._emit_error("track_set 必须是 TrackSet")
            return
        self.track_set = track_set
        valid_ids = set(track_set.ids())
        new_selection = frozenset(tid for tid in self.selection if tid in valid_ids)
        if new_selection != self.selection:
            self.selection = new_selection
            self._selection_revision += 1
            self.sig_selection_changed.emit(self.selection)
        if self.meta is not None and self.meta.frame_count is not None and self.meta.frame_count > 0:
            if self.current_frame >= self.meta.frame_count:
                self.current_frame = self.meta.frame_count - 1
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()

    def set_frame(self, frame: int) -> None:
        if isinstance(frame, bool) or not isinstance(frame, int):
            self.sig_error.emit(f"帧号必须为整数: {frame!r}")
            return
        if frame < 0:
            self.sig_error.emit(f"帧号不能为负: {frame}")
            return
        if self.meta is not None and self.meta.frame_count is not None and self.meta.frame_count > 0:
            if frame >= self.meta.frame_count:
                self.sig_error.emit(f"帧号超出视频范围: {frame} >= {self.meta.frame_count}")
                return
        if frame == self.current_frame:
            return
        self.current_frame = int(frame)
        self._invalidate_display_cache()
        self.sig_frame_changed.emit(self.current_frame)

    def set_selection(self, ids: Iterable[int]) -> None:
        try:
            new_selection = frozenset(int(i) for i in (ids or ()))
        except (TypeError, ValueError) as exc:
            self._emit_error(exc)
            return
        if new_selection == self.selection:
            return
        self.selection = new_selection
        self._selection_revision += 1
        self._invalidate_display_cache()
        self.sig_selection_changed.emit(self.selection)

    def set_filter(self, ids: Iterable[int] | None) -> None:
        if ids is None:
            new_filter = None
        else:
            try:
                new_filter = frozenset(int(i) for i in ids)
            except (TypeError, ValueError) as exc:
                self._emit_error(exc)
                return
        if new_filter == self.filter_ids:
            return
        self.filter_ids = new_filter
        self._filter_revision += 1
        self._invalidate_display_cache()
        self.sig_display_changed.emit()

    def set_hover(self, track_id: int | None) -> None:
        if track_id == self.hover_id:
            return
        self.hover_id = track_id
        self._invalidate_display_cache()

    def set_display(self, display: DisplaySettings) -> None:
        if not isinstance(display, DisplaySettings):
            self._emit_error("display 必须是 DisplaySettings")
            return
        if display == self.display:
            return
        self.display = display
        self._display_revision += 1
        self._invalidate_display_cache()
        self.sig_display_changed.emit()

    def set_calibration(self, calibration: Calibration) -> None:
        if not isinstance(calibration, Calibration):
            self._emit_error("calibration 必须是 Calibration")
            return
        if calibration == self.calibration:
            return
        self.calibration = calibration
        if self.meta is not None and (calibration.fps_override is not None or self.meta.fps > 0):
            index = self.timebase.index if self.timebase is not None else None
            try:
                self.timebase = TimeBase(
                    self.meta, index=index, fps_override=calibration.fps_override
                )
            except ValueError as exc:
                self._emit_error(exc)
        self._invalidate_display_cache()
        self.sig_display_changed.emit()

    def set_analysis_roi(self, roi: ROI | None) -> None:
        self._set_roi("analysis", roi)

    def set_export_roi(self, roi: ROI | None) -> None:
        self._set_roi("export", roi)

    def _set_roi(self, kind: str, roi: ROI | None) -> None:
        if roi is not None:
            if not isinstance(roi, ROI):
                self.sig_error.emit("ROI 必须是 ROI 实例或 None")
                return
            if self.meta is not None and (
                roi.x < 0 or roi.y < 0 or roi.x1 > self.meta.width or roi.y1 > self.meta.height
            ):
                self.sig_error.emit(
                    f"ROI {roi.to_list()} 超出视频画面 {self.meta.width}x{self.meta.height}"
                )
                return
        if kind == "analysis":
            if self.analysis_roi == roi:
                return
            self.analysis_roi = roi
        else:
            if self.export_roi == roi:
                return
            self.export_roi = roi
        self.sig_roi_changed.emit()

    # ----- editing operations -------------------------------------------
    def add_observation_at(
        self, frame: int, x: float, y: float, track_id: int | None = None
    ) -> int | None:
        target_id = self.next_particle_id() if track_id is None else int(track_id)
        try:
            edit_ops.set_observation(self.track_set, target_id, frame, x, y)
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return None
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()
        return target_id

    def move_selected(self, frame: int, delta_by_id: dict[int, tuple[float, float]]) -> None:
        if not isinstance(delta_by_id, dict) or not delta_by_id:
            return
        # Pre-validate to keep group moves atomic on validation errors.
        for raw_id, delta in delta_by_id.items():
            tid = int(raw_id)
            track = self.track_set.get(tid)
            if track is None:
                self.sig_error.emit(f"轨迹不存在: {tid}")
                return
            if track.index_of(int(frame)) is None:
                self.sig_error.emit(f"轨迹 {tid} 在帧 {frame} 没有观测")
                return
            try:
                dx, dy = float(delta[0]), float(delta[1])
            except (TypeError, ValueError, IndexError) as exc:
                self._emit_error(exc)
                return
            if dx != dx or dy != dy or abs(dx) == float("inf") or abs(dy) == float("inf"):
                self.sig_error.emit("位移必须为有限数值")
                return
        try:
            for raw_id, delta in delta_by_id.items():
                edit_ops.move_observation(
                    self.track_set, int(raw_id), int(frame), float(delta[0]), float(delta[1])
                )
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()

    def delete_selected(self, frame: int) -> None:
        ids = [tid for tid in self.selection if self.track_set.get(tid) is not None]
        if not ids:
            return
        try:
            edit_ops.delete_observations(self.track_set, frame, ids)
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return
        valid_ids = set(self.track_set.ids())
        new_selection = frozenset(tid for tid in self.selection if tid in valid_ids)
        if new_selection != self.selection:
            self.selection = new_selection
            self._selection_revision += 1
            self.sig_selection_changed.emit(self.selection)
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()

    def delete_selected_tracks(self) -> None:
        ids = sorted(self.selection)
        if not ids:
            return
        try:
            edit_ops.delete_tracks(self.track_set, ids)
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return
        if self.selection:
            self.selection = frozenset()
            self._selection_revision += 1
            self.sig_selection_changed.emit(self.selection)
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()

    def merge_selected(self) -> int | None:
        ids = sorted(self.selection)
        try:
            keep_id = edit_ops.merge_tracks(self.track_set, ids)
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return None
        new_selection = frozenset({keep_id})
        if new_selection != self.selection:
            self.selection = new_selection
            self._selection_revision += 1
            self.sig_selection_changed.emit(self.selection)
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()
        return keep_id

    def merge_tracks(self, track_ids: Iterable[int]) -> int | None:
        try:
            keep_id = edit_ops.merge_tracks(self.track_set, list(track_ids))
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return None
        valid_ids = set(self.track_set.ids())
        new_selection = frozenset(tid for tid in self.selection if tid in valid_ids)
        if new_selection != self.selection:
            self.selection = new_selection
            self._selection_revision += 1
            self.sig_selection_changed.emit(self.selection)
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()
        return keep_id

    def split_track_at(self, track_id: int, frame: int) -> int | None:
        try:
            new_id = edit_ops.split_track(self.track_set, int(track_id), int(frame))
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return None
        self._invalidate_display_cache()
        self.sig_tracks_changed.emit()
        return new_id

    def relabel_track(self, old_id: int, new_id: int) -> None:
        try:
            edit_ops.relabel_track(self.track_set, int(old_id), int(new_id))
        except (CoreValidationError, ValueError) as exc:
            self._emit_error(exc)
            return
        changed_selection = False
        if int(old_id) in self.selection:
            new_selection = frozenset(
                int(new_id) if tid == int(old_id) else tid for tid in self.selection
            )
            self.selection = new_selection
            self._selection_revision += 1
            changed_selection = True
        if self.filter_ids is not None and int(old_id) in self.filter_ids:
            self.filter_ids = frozenset(
                int(new_id) if tid == int(old_id) else tid for tid in self.filter_ids
            )
            self._filter_revision += 1
        self._invalidate_display_cache()
        if changed_selection:
            self.sig_selection_changed.emit(self.selection)
        self.sig_tracks_changed.emit()

    # ----- display list ---------------------------------------------------
    def display_list(self) -> DisplayList:
        timebase = self._effective_timebase()
        try:
            display_key = self.display.model_dump_json()
        except Exception:
            display_key = repr(self.display)
        calib_key = (
            self.calibration.px_per_um,
            self.calibration.fps_override,
        )
        timebase_key = (
            id(timebase.index) if timebase.index is not None else None,
            timebase.fps,
            timebase.is_vfr,
            timebase.meta.width,
            timebase.meta.height,
        )
        meta_key = (
            None
            if self.meta is None
            else (self.meta.width, self.meta.height, self.meta.frame_count, self.meta.fps)
        )
        key = (
            id(self.track_set),
            self.track_set.revision,
            self.current_frame,
            self._display_revision,
            self._selection_revision,
            self._filter_revision,
            self.selection,
            self.filter_ids,
            self.hover_id,
            display_key,
            calib_key,
            timebase_key,
            meta_key,
        )
        if self._cached_key == key and self._cached_display_list is not None:
            return self._cached_display_list
        view = ViewState(
            selected_ids=frozenset(self.selection),
            filter_ids=self.filter_ids,
            hover_id=self.hover_id,
        )
        dl = build_display_list(
            self.track_set,
            self.current_frame,
            self.display,
            self.calibration,
            timebase,
            view,
        )
        self._cached_key = key
        self._cached_display_list = dl
        return dl
