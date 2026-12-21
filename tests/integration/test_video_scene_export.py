from pathlib import Path

from PySide6.QtGui import QPixmap

from src.view.video_scene import VideoScene


class _FakeWriterBase:
    last_instance = None

    def __init__(self):
        type(self).last_instance = self
        self.writes = 0
        self.released = False
        self.path = None

    def open(self, path, *args, **kwargs):
        self.path = path
        Path(path).write_bytes(b"")
        return True

    def isOpened(self):
        return True

    def write(self, frame):
        self.writes += 1
        with open(self.path, "ab") as file:
            file.write(b"x")

    def release(self):
        self.released = True


class _FailingWriter(_FakeWriterBase):
    def isOpened(self):
        return False


def test_change_to_next_frame_wraps_within_loaded_range(qapp):
    scene = VideoScene()
    calls = []
    scene.change_display = lambda index: calls.append(index)
    scene.frames_base64 = {5: b"", 6: b"", 7: b""}
    scene.current_frame_index = 7
    scene.change_to_next_frame()
    assert calls == [5]

    scene.current_frame_index = 5
    scene.change_to_next_frame()
    assert calls[-1] == 6

    scene.frames_base64 = {}
    scene.change_to_next_frame()
    assert len(calls) == 2


def test_export_without_frames_reports_error(qapp, tmp_path):
    scene = VideoScene()
    errors = []
    scene.sig_export_failed.connect(errors.append)
    target = tmp_path / "out.avi"
    scene.export(str(target), 10)
    assert errors and "没有可导出" in errors[0]
    assert not target.exists()
    assert not list(tmp_path.iterdir())


def test_export_rejects_invalid_extension(qapp, tmp_path):
    scene = VideoScene()
    scene.frames_base64 = {1: b""}
    errors = []
    scene.sig_export_failed.connect(errors.append)
    target = tmp_path / "out.UNKNOWN"
    scene.export(str(target), 10)
    assert errors and "不支持" in errors[0]
    assert not target.exists()


def test_export_uppercase_extension_success_uses_temp_file(monkeypatch, qapp, tmp_path):
    import src.view.video_scene as video_scene_module

    monkeypatch.setattr(video_scene_module.cv2, "VideoWriter", _FakeWriterBase)
    scene = VideoScene()
    scene.current_frame_item.setPixmap(QPixmap(20, 16))
    scene.frames_base64 = {1: b""}
    scene.change_display = lambda index: None
    finished = []
    failed = []
    scene.sig_export_finish.connect(lambda: finished.append(True))
    scene.sig_export_failed.connect(failed.append)
    target = tmp_path / "clip.AVI"
    scene.export(str(target), 10)
    assert finished == [True]
    assert failed == []
    assert target.exists()
    # temp .part.avi must be gone after successful replacement
    assert [p.name for p in tmp_path.iterdir()] == ["clip.AVI"]
    writer = _FakeWriterBase.last_instance
    assert writer.writes == 1
    assert writer.released is True
    assert writer.path == str(tmp_path / "clip.part.avi")


def test_export_writer_failure_cleans_temp_file(monkeypatch, qapp, tmp_path):
    import src.view.video_scene as video_scene_module

    monkeypatch.setattr(video_scene_module.cv2, "VideoWriter", _FailingWriter)
    scene = VideoScene()
    scene.current_frame_item.setPixmap(QPixmap(20, 16))
    scene.frames_base64 = {1: b""}
    scene.change_display = lambda index: None
    errors = []
    scene.sig_export_failed.connect(errors.append)
    target = tmp_path / "out.avi"
    scene.export(str(target), 10)
    assert errors and "无法创建视频写入器" in errors[0]
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []
