import logging
import sys

from qtracker.logging_setup import log_unhandled_exception, setup_logging


def test_setup_logging_writes_rotating_file(tmp_path):
    log_path = setup_logging(tmp_path, level=logging.INFO)
    assert log_path == tmp_path / "qtracker.log"
    logging.getLogger("qtracker.test").info("测试日志条目")
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "测试日志条目" in log_path.read_text(encoding="utf-8")


def test_log_unhandled_exception_records_traceback(caplog):
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        exc_type, exc_value, exc_tb = sys.exc_info()
    with caplog.at_level(logging.ERROR, logger="qtracker.unhandled"):
        log_unhandled_exception(exc_type, exc_value, exc_tb, context="单元测试")
    text = caplog.text
    assert "未捕获异常" in text
    assert "boom" in text
    assert "Traceback" in text
