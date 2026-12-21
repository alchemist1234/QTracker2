"""QUndoCommand implementations for track edits and re-analysis."""

from __future__ import annotations

from typing import Callable, Iterable

from PySide6.QtGui import QUndoCommand

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ObservationSource, Track, TrackSet
from qtracker.core.tracking import edits as edit_ops

_DEFAULT_SOURCE = ObservationSource.MANUAL


def _copy_track(ts: TrackSet, track_id: int) -> Track | None:
    track = ts.get(int(track_id))
    return track.copy() if track is not None else None


def _restore_track(ts: TrackSet, track_id: int, snapshot: Track | None) -> None:
    existing = ts.get(int(track_id))
    if snapshot is None:
        if existing is not None:
            ts.remove_track(int(track_id))
        return
    track = snapshot.copy()
    if existing is not None:
        ts.replace_track(track)
    else:
        ts.add_track_with_id(track)


def _replace_all(ts: TrackSet, arrays: dict) -> None:
    parsed = TrackSet.from_csr(arrays)
    existing_next_id = ts.next_id
    ts.clear()
    for track in parsed:
        ts.add_track_with_id(track.copy())
    ts.next_id = max(existing_next_id, parsed.next_id, ts.next_id)


class _TrackCommand(QUndoCommand):
    def __init__(self, track_set: TrackSet, text: str = "", on_change: Callable[[], None] | None = None):
        super().__init__(text)
        self.track_set = track_set
        self._on_change = on_change

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()


class SetObservationCommand(_TrackCommand):
    """Add/update a single observation (used for add and move operations)."""

    def __init__(
        self,
        track_set: TrackSet,
        track_id: int | None,
        frame: int,
        x: float,
        y: float,
        *,
        source: ObservationSource = _DEFAULT_SOURCE,
        text: str = "编辑粒子",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        self.requested_track_id = track_id
        self.frame = int(frame)
        self.x = float(x)
        self.y = float(y)
        self.source = source
        self.resolved_track_id: int | None = None if track_id is None else int(track_id)
        self._prepared = False
        self._before: Track | None = None
        self._after: Track | None = None

    def redo(self) -> None:
        if not self._prepared:
            if self.requested_track_id is not None:
                self._before = _copy_track(self.track_set, int(self.requested_track_id))
            else:
                self._before = None
            new_id = edit_ops.set_observation(
                self.track_set,
                None if self.requested_track_id is None else int(self.requested_track_id),
                self.frame,
                self.x,
                self.y,
                source=self.source,
            )
            self.resolved_track_id = int(new_id)
            self._after = _copy_track(self.track_set, self.resolved_track_id)
            self._prepared = True
        else:
            if self.resolved_track_id is None:
                raise CoreValidationError("命令尚未初始化")
            _restore_track(self.track_set, self.resolved_track_id, self._after)
        self._changed()

    def undo(self) -> None:
        if self.resolved_track_id is None:
            return
        _restore_track(self.track_set, self.resolved_track_id, self._before)
        self._changed()


class DeleteObservationsCommand(_TrackCommand):
    def __init__(
        self,
        track_set: TrackSet,
        frame: int,
        track_ids: Iterable[int],
        *,
        text: str = "删除所选观测",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        self.frame = int(frame)
        self.track_ids = sorted({int(tid) for tid in track_ids})
        self._prepared = False
        self._before: dict[int, Track | None] = {}
        self._after: dict[int, Track | None] = {}

    def redo(self) -> None:
        if not self._prepared:
            self._before = {tid: _copy_track(self.track_set, tid) for tid in self.track_ids}
            edit_ops.delete_observations(self.track_set, self.frame, self.track_ids)
            all_ids = set(self.track_ids) | set(self._before)
            self._after = {tid: _copy_track(self.track_set, tid) for tid in all_ids}
            self._prepared = True
        else:
            for tid, snapshot in self._after.items():
                _restore_track(self.track_set, tid, snapshot)
        self._changed()

    def undo(self) -> None:
        for tid, snapshot in self._before.items():
            _restore_track(self.track_set, tid, snapshot)
        self._changed()


class DeleteTrackCommand(_TrackCommand):
    def __init__(
        self,
        track_set: TrackSet,
        track_ids: int | Iterable[int],
        *,
        text: str = "删除轨迹",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        if isinstance(track_ids, (int,)) or hasattr(track_ids, "__index__"):
            ids = [int(track_ids)]
        else:
            ids = sorted({int(tid) for tid in track_ids})
        self.track_ids = ids
        self._prepared = False
        self._before: dict[int, Track | None] = {}

    def redo(self) -> None:
        if not self._prepared:
            self._before = {tid: _copy_track(self.track_set, tid) for tid in self.track_ids}
            edit_ops.delete_tracks(self.track_set, self.track_ids)
            self._prepared = True
        else:
            for tid in self.track_ids:
                _restore_track(self.track_set, tid, None)
        self._changed()

    def undo(self) -> None:
        for tid, snapshot in self._before.items():
            _restore_track(self.track_set, tid, snapshot)
        self._changed()


class MergeTracksCommand(_TrackCommand):
    def __init__(
        self,
        track_set: TrackSet,
        track_ids: Iterable[int],
        *,
        text: str = "合并粒子",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        self.track_ids = sorted({int(tid) for tid in track_ids})
        self.kept_id: int | None = None
        self._prepared = False
        self._before: dict[int, Track | None] = {}
        self._after: dict[int, Track | None] = {}

    def redo(self) -> None:
        if not self._prepared:
            self._before = {tid: _copy_track(self.track_set, tid) for tid in self.track_ids}
            self.kept_id = edit_ops.merge_tracks(self.track_set, self.track_ids)
            all_ids = set(self.track_ids) | {self.kept_id}
            self._after = {tid: _copy_track(self.track_set, tid) for tid in all_ids}
            self._prepared = True
        else:
            for tid, snapshot in self._after.items():
                _restore_track(self.track_set, tid, snapshot)
        self._changed()

    def undo(self) -> None:
        for tid, snapshot in self._before.items():
            _restore_track(self.track_set, tid, snapshot)
        self._changed()


class SplitTrackCommand(_TrackCommand):
    def __init__(
        self,
        track_set: TrackSet,
        track_id: int,
        frame: int,
        *,
        text: str = "拆分轨迹",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        self.track_id = int(track_id)
        self.frame = int(frame)
        self.new_track_id: int | None = None
        self._prepared = False
        self._before: dict[int, Track | None] = {}
        self._after: dict[int, Track | None] = {}

    def redo(self) -> None:
        if not self._prepared:
            self._before = {self.track_id: _copy_track(self.track_set, self.track_id)}
            new_id = edit_ops.split_track(self.track_set, self.track_id, self.frame)
            self.new_track_id = int(new_id)
            self._after = {
                self.track_id: _copy_track(self.track_set, self.track_id),
                self.new_track_id: _copy_track(self.track_set, self.new_track_id),
            }
            self._prepared = True
        else:
            for tid, snapshot in self._after.items():
                _restore_track(self.track_set, tid, snapshot)
        self._changed()

    def undo(self) -> None:
        for tid, snapshot in self._before.items():
            _restore_track(self.track_set, tid, snapshot)
        if self.new_track_id is not None:
            _restore_track(self.track_set, self.new_track_id, None)
        self._changed()


class RelabelTrackCommand(_TrackCommand):
    def __init__(
        self,
        track_set: TrackSet,
        old_id: int,
        new_id: int,
        *,
        text: str = "重命名粒子",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        self.old_id = int(old_id)
        self.new_id = int(new_id)
        self._prepared = False
        self._before_old: Track | None = None
        self._before_new: Track | None = None
        self._after_new: Track | None = None

    def redo(self) -> None:
        if not self._prepared:
            self._before_old = _copy_track(self.track_set, self.old_id)
            self._before_new = _copy_track(self.track_set, self.new_id)
            edit_ops.relabel_track(self.track_set, self.old_id, self.new_id)
            self._after_new = _copy_track(self.track_set, self.new_id)
            self._prepared = True
        else:
            _restore_track(self.track_set, self.old_id, None)
            _restore_track(self.track_set, self.new_id, self._after_new)
        self._changed()

    def undo(self) -> None:
        _restore_track(self.track_set, self.new_id, self._before_new)
        _restore_track(self.track_set, self.old_id, self._before_old)
        self._changed()


class InterpolateGapCommand(_TrackCommand):
    def __init__(
        self,
        track_set: TrackSet,
        track_id: int,
        frame_from: int,
        frame_to: int,
        *,
        text: str = "补齐缺口",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        self.track_id = int(track_id)
        self.frame_from = int(frame_from)
        self.frame_to = int(frame_to)
        self.inserted = 0
        self._prepared = False
        self._before: Track | None = None
        self._after: Track | None = None

    def redo(self) -> None:
        if not self._prepared:
            self._before = _copy_track(self.track_set, self.track_id)
            self.inserted = edit_ops.interpolate_gap(
                self.track_set, self.track_id, self.frame_from, self.frame_to
            )
            self._after = _copy_track(self.track_set, self.track_id)
            self._prepared = True
        else:
            _restore_track(self.track_set, self.track_id, self._after)
        self._changed()

    def undo(self) -> None:
        _restore_track(self.track_set, self.track_id, self._before)
        self._changed()


class ReplaceTracksCommand(_TrackCommand):
    """Replace the entire TrackSet (re-analysis) while keeping old data for undo."""

    def __init__(
        self,
        track_set: TrackSet,
        new_tracks: TrackSet,
        *,
        old_tracks: TrackSet | None = None,
        text: str = "重新分析",
        on_change: Callable[[], None] | None = None,
    ):
        super().__init__(track_set, text, on_change)
        if not isinstance(new_tracks, TrackSet):
            raise CoreValidationError("ReplaceTracksCommand 需要 TrackSet")
        old_source = old_tracks if old_tracks is not None else track_set
        self._old_csr = old_source.to_csr()
        self._new_csr = new_tracks.to_csr()

    def redo(self) -> None:
        _replace_all(self.track_set, self._new_csr)
        self._changed()

    def undo(self) -> None:
        _replace_all(self.track_set, self._old_csr)
        self._changed()
