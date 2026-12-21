import logging

import numpy as np

from src.worker import Analyzer
from tests.fixtures.common import DefaultSettings


def _make_frame(squares):
    frame = np.zeros((100, 100), dtype=np.uint8)
    for y0, y1, x0, x1 in squares:
        frame[y0:y1, x0:x1] = 255
    return frame


def _patch_pipeline(monkeypatch, analyzer):
    monkeypatch.setattr(analyzer, "smooth", lambda frame: (frame, frame))
    monkeypatch.setattr(analyzer, "binary", lambda gray: gray)


def test_analyzer_ids_start_at_one_and_track(monkeypatch, qapp):
    analyzer = Analyzer(DefaultSettings())
    _patch_pipeline(monkeypatch, analyzer)

    frame1 = _make_frame([(10, 25, 10, 25)])
    result1 = analyzer.analyze(1, frame1)
    assert list(result1.keys()) == [1]

    # Same particle moved by 2 pixels -> keeps ID 1; extra particle gets ID 2
    frame2 = _make_frame([(12, 27, 12, 27), (60, 80, 60, 75)])
    result2 = analyzer.analyze(2, frame2)
    assert set(result2.keys()) == {1, 2}

    analyzer.stop()
    assert analyzer.max_label == 1
    result_after_stop = analyzer.analyze(3, frame1)
    assert list(result_after_stop.keys()) == [1]


def test_analyzer_logs_and_reports_errors(monkeypatch, caplog, qapp):
    analyzer = Analyzer(DefaultSettings())
    errors = []
    analyzer.sig_error.connect(errors.append)

    def broken_smooth(frame):
        raise RuntimeError("smooth failed")

    monkeypatch.setattr(analyzer, "smooth", broken_smooth)
    with caplog.at_level(logging.ERROR):
        result = analyzer.analyze(1, _make_frame([]))
    assert result == {}
    assert errors and "smooth failed" in errors[0]
    assert "粒子分析过程中发生异常" in caplog.text
    assert "Traceback" in caplog.text
