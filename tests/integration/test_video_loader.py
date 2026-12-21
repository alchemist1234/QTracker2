import cv2
import numpy as np

from src.worker import VideoLoader
from tests.fixtures.common import DefaultSettings


class FakeCapture:
    def __init__(self, frame_count=5, on_read=None, report_frame_count=True):
        self.frame_count = frame_count
        self.report_frame_count = report_frame_count
        self.index = 0
        self.on_read = on_read
        self.released = False
        self.read_calls = 0

    def isOpened(self):
        return True

    def get(self, prop):
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return 4
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return 3
        if prop == cv2.CAP_PROP_FPS:
            return 10
        if prop == cv2.CAP_PROP_FRAME_COUNT:
            return self.frame_count if self.report_frame_count else 0
        return 0

    def read(self):
        if self.on_read is not None:
            self.on_read(self.index)
        if self.index >= self.frame_count:
            return False, None
        frame = np.zeros((3, 4, 3), dtype=np.uint8)
        frame[:, :] = self.index + 1
        self.index += 1
        self.read_calls += 1
        return True, frame

    def release(self):
        self.released = True


def _connect_loader(loader):
    metas, frames, finished = [], [], []
    loader.sig_meta_info_updated.connect(lambda s, m: metas.append((s, m)))
    loader.sig_frame_finished.connect(lambda s, i, f: frames.append((s, i, f)))
    loader.sig_all_frame_finished.connect(lambda s: finished.append(s))
    return metas, frames, finished


def test_video_loader_normal_load_and_meta(monkeypatch, qapp):
    capture = FakeCapture(frame_count=4)
    monkeypatch.setattr("src.worker.cv2.VideoCapture", lambda path: capture)
    loader = VideoLoader(DefaultSettings())
    metas, frames, finished = _connect_loader(loader)

    session = loader.prepare_load()
    loader.load("fake.avi", session)

    assert [(s, i) for s, i, _ in frames] == [(session, 1), (session, 2), (session, 3), (session, 4)]
    assert metas[0][1].frame_count == 4
    assert finished == [session]
    assert capture.released is True
    # frame 3 (local index 3) stores original frame value 3 in frame buffer
    assert int(frames[2][2][0, 0, 0]) == 3


def test_video_loader_applies_frame_range_and_warns(monkeypatch, caplog, qapp):
    capture = FakeCapture(frame_count=6)
    monkeypatch.setattr("src.worker.cv2.VideoCapture", lambda path: capture)
    settings = DefaultSettings()
    from src.settings.default_settings import SettingKey

    settings.set_value(SettingKey.start_frame, 2)
    settings.set_value(SettingKey.stop_frame, 4)
    loader = VideoLoader(settings)
    metas, frames, finished = _connect_loader(loader)
    session = loader.prepare_load()
    loader.load("fake.avi", session)
    assert [i for _, i, _ in frames] == [1, 2, 3]
    assert metas[0][1].frame_count == 3
    assert finished == [session]

    # Invalid combination: start > stop is corrected with a warning, not whole video
    settings.set_value(SettingKey.start_frame, 5)
    settings.set_value(SettingKey.stop_frame, 2)
    loader2 = VideoLoader(settings)
    metas2, frames2, finished2 = _connect_loader(loader2)
    session2 = loader2.prepare_load()
    with caplog.at_level("WARNING"):
        loader2.load("fake.avi", session2)
    assert [i for _, i, _ in frames2] == [1]
    assert metas2[0][1].frame_count == 1
    assert "大于结束帧" in caplog.text


def test_video_loader_cancel_during_load(monkeypatch, qapp):
    holder = {}
    capture = FakeCapture(frame_count=10)

    def on_read(index):
        if index == 1:
            holder["loader"].request_cancel()

    capture.on_read = on_read
    monkeypatch.setattr("src.worker.cv2.VideoCapture", lambda path: capture)
    loader = VideoLoader(DefaultSettings())
    holder["loader"] = loader
    metas, frames, finished = _connect_loader(loader)

    session = loader.prepare_load()
    loader.load("fake.avi", session)
    assert len(frames) == 1
    assert finished == []
    assert capture.released is True


def test_video_loader_ignores_superseded_session(monkeypatch, qapp):
    captures = []

    def factory(path):
        capture = FakeCapture(frame_count=3)
        captures.append(capture)
        return capture

    monkeypatch.setattr("src.worker.cv2.VideoCapture", factory)
    loader = VideoLoader(DefaultSettings())
    metas, frames, finished = _connect_loader(loader)

    session_old = loader.prepare_load()
    session_new = loader.prepare_load()
    # The old queued session must abort immediately without opening the video
    loader.load("old.avi", session_old)
    assert frames == [] and metas == [] and finished == []

    loader.load("new.avi", session_new)
    assert len(frames) == 3
    assert finished == [session_new]
    # old loader never opened; only new load created a capture
    assert len(captures) == 1


def test_video_loader_unknown_frame_count_reads_to_eof(monkeypatch, qapp):
    capture = FakeCapture(frame_count=5, report_frame_count=False)
    monkeypatch.setattr("src.worker.cv2.VideoCapture", lambda path: capture)
    loader = VideoLoader(DefaultSettings())
    metas, frames, finished = _connect_loader(loader)
    session = loader.prepare_load()
    loader.load("fake.avi", session)
    assert len(frames) == 5
    assert finished == [session]
    assert metas[-1][1].frame_count == 5
