import logging
import threading
import time

import pytest

from qtracker.engine.tasks import (
    TaskConflictError,
    TaskManager,
    TaskSnapshot,
    TaskState,
)
from qtracker.core.errors import OperationCancelled


def _wait_final(manager, task_id, qtbot, timeout=4000):
    qtbot.waitUntil(
        lambda: manager.get(task_id) is not None
        and manager.get(task_id).state
        in (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED),
        timeout=timeout,
    )
    return manager.get(task_id)


def test_task_success_callbacks_and_thread_affinity(qapp, qtbot):
    main_thread = threading.get_ident()
    manager = TaskManager(max_workers=2)
    added, updated, finished = [], [], []
    success_calls, finish_calls = [], []
    manager.sig_task_added.connect(added.append)
    manager.sig_task_updated.connect(updated.append)
    manager.sig_task_finished.connect(finished.append)

    def work(ctx):
        ctx.report(0.5, "half")
        return "result-ok"

    try:
        task_id = manager.submit(
            "analysis",
            "测试任务",
            work,
            on_success=lambda result: success_calls.append((result, threading.get_ident())),
            on_finish=lambda snapshot: finish_calls.append((snapshot, threading.get_ident())),
        )
        snapshot = _wait_final(manager, task_id, qtbot)
        qtbot.waitUntil(lambda: bool(finished) and bool(success_calls), timeout=2000)
        assert snapshot.state == TaskState.SUCCEEDED
        assert snapshot.error is None
        assert snapshot.progress == 1.0
        assert snapshot.finished_at is not None
        assert added and added[0].id == task_id and added[0].state == TaskState.QUEUED
        assert any(item.id == task_id and item.state == TaskState.RUNNING for item in updated)
        assert finished[-1].state == TaskState.SUCCEEDED
        assert success_calls == [("result-ok", main_thread)]
        assert finish_calls[0][0].state == TaskState.SUCCEEDED
        assert finish_calls[0][1] == main_thread
    finally:
        manager.shutdown()


def test_task_failure_logs_traceback_and_no_success_callback(caplog):
    manager = TaskManager(max_workers=1)
    success = []
    finished = []

    def fail(ctx):
        raise ValueError("boom")

    with caplog.at_level(logging.ERROR, logger="qtracker.engine.tasks"):
        try:
            task_id = manager.submit(
                "analysis",
                "失败任务",
                fail,
                on_success=success.append,
                on_finish=finished.append,
            )
            deadline = time.time() + 3
            while time.time() < deadline:
                snapshot = manager.get(task_id)
                if snapshot and snapshot.state == TaskState.FAILED:
                    break
                time.sleep(0.01)
            snapshot = manager.get(task_id)
            assert snapshot.state == TaskState.FAILED
            assert "ValueError: boom" in (snapshot.error or "")
            assert snapshot.finished_at is not None
            assert success == []
            # on_finish runs on the Qt main thread event loop; process events briefly
            from PySide6.QtWidgets import QApplication

            QApplication.processEvents()
            deadline = time.time() + 2
            while time.time() < deadline and not finished:
                QApplication.processEvents()
                time.sleep(0.01)
            assert finished and finished[0].state == TaskState.FAILED
        finally:
            manager.shutdown()
    assert "后台任务执行失败" in caplog.text
    assert "ValueError" in caplog.text
    assert "Traceback" in caplog.text


def test_cancel_running_task(qtbot):
    manager = TaskManager(max_workers=1)
    started = threading.Event()
    success = []
    try:
        def work(ctx):
            started.set()
            for _ in range(500):
                ctx.check_cancelled()
                time.sleep(0.01)
            return "never"

        task_id = manager.submit("analysis", "可取消", work, on_success=success.append)
        qtbot.waitUntil(started.is_set, timeout=2000)
        qtbot.waitUntil(
            lambda: manager.get(task_id).state == TaskState.RUNNING, timeout=2000
        )
        begin = time.perf_counter()
        assert manager.cancel(task_id) is True
        snapshot = _wait_final(manager, task_id, qtbot, timeout=2000)
        assert time.perf_counter() - begin < 1.0
        assert snapshot.state == TaskState.CANCELLED
        assert snapshot.message == "已取消"
        assert success == []
    finally:
        manager.shutdown()


def test_cancel_queued_task_never_runs(qtbot):
    manager = TaskManager(max_workers=1)
    gate = threading.Event()
    called = []
    try:
        first = manager.submit("work", "占位", lambda ctx: (gate.wait(3.0), "one")[1])
        qtbot.waitUntil(lambda: manager.get(first).state == TaskState.RUNNING, timeout=2000)

        def queued_fn(ctx):
            called.append(True)

        second = manager.submit("work", "排队任务", queued_fn)
        assert manager.get(second).state == TaskState.QUEUED
        assert manager.cancel(second) is True
        snapshot = _wait_final(manager, second, qtbot, timeout=2000)
        assert snapshot.state == TaskState.CANCELLED
        assert called == []
        gate.set()
        first_snapshot = _wait_final(manager, first, qtbot, timeout=2000)
        assert first_snapshot.state == TaskState.SUCCEEDED
    finally:
        gate.set()
        manager.shutdown()


def test_progress_monotonic_and_throttled(qtbot):
    manager = TaskManager(max_workers=1)
    updates = []
    try:
        manager.sig_task_updated.connect(updates.append)

        def work(ctx):
            for _ in range(40):
                ctx.report(0.2, "")
            ctx.report(0.1, "")  # backward report should be ignored
            for value in [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]:
                ctx.report(value, "")
            return "done"

        task_id = manager.submit("work", "进度", work)
        snapshot = _wait_final(manager, task_id, qtbot, timeout=3000)
        assert snapshot.state == TaskState.SUCCEEDED
        assert snapshot.progress == 1.0
        task_updates = [item for item in updates if item.id == task_id]
        progresses = [item.progress for item in task_updates if item.progress is not None]
        assert progresses == sorted(progresses)
        # 48 reports without sleeps must be throttled to far fewer than 48 updates
        assert len(task_updates) < 20
    finally:
        manager.shutdown()


def test_exclusive_key_conflict_and_reuse(qtbot):
    manager = TaskManager(max_workers=2)
    gate = threading.Event()
    try:
        first = manager.submit(
            "analysis", "一", lambda ctx: (gate.wait(3.0), "a")[1], exclusive_key="analysis"
        )
        with pytest.raises(TaskConflictError):
            manager.submit("analysis", "二", lambda ctx: "b", exclusive_key="analysis")
        # A different exclusive key is allowed
        other = manager.submit("other", "其他", lambda ctx: "c", exclusive_key="other")
        _wait_final(manager, other, qtbot)
        gate.set()
        _wait_final(manager, first, qtbot)
        third = manager.submit("analysis", "三", lambda ctx: "d", exclusive_key="analysis")
        assert _wait_final(manager, third, qtbot).state == TaskState.SUCCEEDED
    finally:
        gate.set()
        manager.shutdown()


def test_cancel_all_wait_timeout_and_cooperative(qtbot):
    manager = TaskManager(max_workers=2)
    block = threading.Event()
    started = threading.Event()
    try:
        task_id = manager.submit(
            "work",
            "不配合取消",
            lambda ctx: (started.set(), block.wait(3.0), "done")[2],
        )
        qtbot.waitUntil(started.is_set, timeout=2000)
        begin = time.perf_counter()
        result = manager.cancel_all(wait_ms=120)
        elapsed = time.perf_counter() - begin
        assert result is False
        assert 0.08 <= elapsed < 1.0
        block.set()
        snapshot = _wait_final(manager, task_id, qtbot, timeout=2000)
        assert snapshot.state == TaskState.CANCELLED

        def cooperative(ctx):
            for _ in range(500):
                ctx.check_cancelled()
                time.sleep(0.005)

        task2 = manager.submit("work", "配合取消", cooperative)
        qtbot.waitUntil(lambda: manager.get(task2).state == TaskState.RUNNING, timeout=2000)
        assert manager.cancel_all(wait_ms=2000) is True
        assert manager.get(task2).state == TaskState.CANCELLED
        assert manager.active() == []
    finally:
        block.set()
        manager.shutdown()


def test_get_active_and_shutdown_rejects_submit(qtbot):
    manager = TaskManager(max_workers=1)
    gate = threading.Event()
    task_id = manager.submit("work", "x", lambda ctx: (gate.wait(2.0), "ok")[1])
    assert manager.active() and manager.active()[0].id == task_id
    gate.set()
    _wait_final(manager, task_id, qtbot)
    assert manager.active() == []
    assert manager.get("missing") is None
    manager.shutdown()
    with pytest.raises(RuntimeError):
        manager.submit("work", "after-close", lambda ctx: 1)
