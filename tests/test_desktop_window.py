"""Phase 1 automated tests for the PySide6 SmartVault Desktop Window & Drag-and-Drop helpers."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton

from sfs.config import Settings
from sfs.container import SfsContainer
from sfs.desktop.drag_drop import build_file_mime_data, extract_dropped_folders
from sfs.desktop.main_window import SmartVaultWindow
from tests.conftest import CountingVisionEmbedder, NoOpOcrBackend
from tests.test_docs_ocr import MockTextEmbedder


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture()
def window_container(tmp_path: Path):
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    c = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=NoOpOcrBackend(),
    )
    yield c
    c.close()


def test_extract_dropped_folders_filters_files_and_deduplicates(tmp_path: Path) -> None:
    folder_a = tmp_path / "Photos"
    folder_b = tmp_path / "Docs"
    plain_file = tmp_path / "note.txt"
    folder_a.mkdir()
    folder_b.mkdir()
    plain_file.write_text("hello", encoding="utf-8")

    mime = QMimeData()
    mime.setUrls(
        [
            QUrl.fromLocalFile(str(folder_a)),
            QUrl.fromLocalFile(str(plain_file)),
            QUrl.fromLocalFile(str(folder_a)),
            QUrl.fromLocalFile(str(folder_b)),
        ]
    )

    folders = extract_dropped_folders(mime)
    assert folders == [str(folder_a.resolve()), str(folder_b.resolve())]


def test_build_file_mime_data_creates_native_local_urls(tmp_path: Path) -> None:
    f1 = tmp_path / "invoice.pdf"
    f1.write_bytes(b"%PDF-1.4")
    missing = tmp_path / "does_not_exist.pdf"

    mime = build_file_mime_data([f1, missing])
    assert mime.hasUrls()
    urls = mime.urls()
    assert len(urls) == 1
    assert Path(urls[0].toLocalFile()).resolve() == f1.resolve()
    assert str(f1.resolve()) in mime.text()


def test_folder_drop_zone_defers_signal_so_windows_explorer_never_freezes(qapp, tmp_path: Path) -> None:
    """Regression test: dropEvent must return BEFORE folders_dropped fires so OLE DoDragDrop never deadlocks Explorer."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDropEvent

    from sfs.desktop.drag_drop import FolderDropZone

    folder = tmp_path / "DroppedDownloads"
    folder.mkdir()

    zone = FolderDropZone("Drop here", "Hint")
    received: list[list[str]] = []
    zone.folders_dropped.connect(received.append)

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    ev = QDropEvent(
        QPointF(10, 10),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    zone.dropEvent(ev)

    # Immediately after dropEvent returns, slot MUST NOT have run synchronously yet!
    assert ev.isAccepted()
    assert received == []

    # On next event loop tick, slot fires cleanly with the dropped folder
    qapp.processEvents()
    assert received == [[str(folder.resolve())]]


def test_folder_watch_redesign_has_table_summary_and_selection_footer(
    qapp, window_container, tmp_path: Path, monkeypatch
) -> None:
    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        assert fv._watched_title.text().startswith("Watched Folders")
        assert fv._btn_add.text() == "+  Add Folder"
        assert not fv._rail_wrap.isHidden()
        assert fv._summary_photos._value_label.text() == "0"
        assert fv._summary_docs._value_label.text() == "0"
        assert fv._summary_sync._value_label.text() == "Never"
        assert fv._selection_lbl.text() == "0 selected"
        assert not fv._btn_remove.isEnabled()
        assert fv._drop_zone.acceptDrops()
        assert fv._drop_zone._hint.isHidden()

        root = tmp_path / "Watched Photos"
        root.mkdir()
        window_container.root_repo.add_root(str(root))
        fv.refresh_lists()
        item = next(
            fv._folder_list.item(i)
            for i in range(fv._folder_list.count())
            if fv._folder_list.item(i).text() == root.name
        )
        row = fv._folder_list.itemWidget(item)
        assert row is not None
        assert row.property("class") == "folderRow"
        assert row.property("selected") is False
        assert item.icon().isNull()
        assert fv._format_updated(None) == "No indexed files yet"
        status = next(
            label for label in row.findChildren(QLabel)
            if label.property("class") == "folderStatus"
        )
        updated = row.findChild(QLabel, "FolderUpdated")
        assert status.text() == "Not indexed"
        assert status.property("state") == "idle"
        assert updated is not None and updated.text() == "No indexed files yet"
        checkbox = row.findChild(QCheckBox)
        assert checkbox is not None
        checkbox.setChecked(True)
        assert item.isSelected()
        assert fv._selection_lbl.text() == "1 selected"
        assert fv._btn_remove.isEnabled()
        monkeypatch.setattr(fv, "_confirm_remove_folders", lambda _names: True)
        fv._remove_selected_folder()
        assert fv._folder_list.count() == 0
        assert fv._selection_lbl.text() == "0 selected"
        assert not fv._btn_remove.isEnabled()
        assert window_container.root_repo.list_roots() == []
    finally:
        win.close()


def test_home_is_primary_search_view_without_duplicate_action_cards(qapp, window_container) -> None:
    win = SmartVaultWindow(window_container)
    try:
        cards = [
            widget
            for widget in win.home_view.findChildren(QPushButton)
            if widget.property("class") == "actionCard"
        ]

        assert cards == []
        assert win.home_view._search_input.isVisible() is False  # Home is not shown until the window is shown.
        assert win.home_view._search_input.accessibleName() == "Search files"
        assert win.home_view._results_view is win.find_view
    finally:
        win.close()


def test_window_shutdown_waits_for_active_indexing_workers(qapp, window_container) -> None:
    from PySide6.QtCore import QRunnable, QThreadPool

    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    class _BlockingWorker(QRunnable):
        def run(self) -> None:
            started.set()
            release.wait()
            finished.set()

    win = SmartVaultWindow(window_container)
    pool = QThreadPool.globalInstance()
    releaser = threading.Thread(
        target=lambda: (time.sleep(0.05), release.set()),
        name="test-release-index-worker",
    )
    try:
        pool.start(_BlockingWorker())
        assert started.wait(2.0)
        releaser.start()
        win.close()
        assert finished.is_set()
        assert pool.activeThreadCount() == 0
    finally:
        release.set()
        if releaser.is_alive():
            releaser.join()
        win.close()


def test_folder_watch_reads_photo_metadata_once_per_root(
    qapp, window_container, tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "Photo Root"
    root.mkdir()
    photo_root = window_container.root_repo.add_root(str(root))
    win = SmartVaultWindow(window_container)
    calls = 0
    original = window_container.file_repo.get_prefix_summary

    def _counted_query(path: str):
        nonlocal calls
        calls += 1
        return original(path)

    monkeypatch.setattr(window_container.file_repo, "get_prefix_summary", _counted_query)
    try:
        win.folders_view._make_folder_item(str(root), photo_root.id, None)
        assert calls == 1
    finally:
        win.close()


def test_watched_folder_pane_accepts_folder_drop_with_hover_cue_and_deferred_signal(
    qapp, window_container, tmp_path: Path
) -> None:
    folder = tmp_path / "Drag Target"
    folder.mkdir()
    win = SmartVaultWindow(window_container)
    try:
        pane = win.folders_view._folder_list
        received: list[list[str]] = []
        pane.folders_dropped.connect(received.append)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(folder))])

        enter = QDragEnterEvent(
            QPoint(10, 10),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(pane.viewport(), enter)
        assert pane.acceptDrops()
        assert enter.isAccepted()
        assert pane.property("dragActive") is True
        assert not pane._drop_cue.isHidden()

        drop = QDropEvent(
            QPointF(10, 10),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(pane.viewport(), drop)
        assert drop.isAccepted()
        assert pane.property("dragActive") is False
        assert pane._drop_cue.isHidden()
        assert received == []

        qapp.processEvents()
        assert received == [[str(folder.resolve())]]
    finally:
        win.close()


def test_smartvault_window_navigation_history_and_counts(qapp, test_container) -> None:
    win = SmartVaultWindow(test_container)
    try:
        assert win._crumb_lbl.text() == "Home"
        assert not win._btn_back.isEnabled()
        assert not win._btn_fwd.isEnabled()

        win.navigate_to("folders")
        assert win._crumb_lbl.text() == "Folder Watch"
        assert win._btn_back.isEnabled()
        assert not win._btn_fwd.isEnabled()

        win.go_back()
        assert win._crumb_lbl.text() == "Home"
        assert not win._btn_back.isEnabled()
        assert win._btn_fwd.isEnabled()

        win.go_forward()
        assert win._crumb_lbl.text() == "Folder Watch"

        win.set_engine_ready(True)
        assert win._status_pill.text() == "Ready"
        assert win._status_pill.property("state") == "ready"

        win.refresh_counts()
        assert win._meter_counts.text() == "0 photos • 0 docs"
    finally:
        win.close()


def test_folders_view_remove_photo_and_doc_roots_refreshes_immediately(
    qapp, window_container, sample_images_dir, tmp_path: Path, monkeypatch
) -> None:
    """Regression test: removing a Photo or Doc root must sync monitor cleanly and vanish immediately."""
    docs_dir = tmp_path / "sample_docs"
    docs_dir.mkdir()
    (docs_dir / "receipt.txt").write_text("Electricity Bill Account 99812 Total Rs 1450", encoding="utf-8")

    window_container.monitor.start()
    window_container.pipeline.index_directory(sample_images_dir["root"], recursive=True)
    window_container.doc_pipeline.index_directory(docs_dir, recursive=True)

    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        assert fv._folder_list.count() == 2
        names = [fv._folder_list.item(i).text() for i in range(fv._folder_list.count())]
        assert sample_images_dir["root"].name in names
        assert "sample_docs" in names
        for i in range(fv._folder_list.count()):
            row = fv._folder_list.itemWidget(fv._folder_list.item(i))
            assert row is not None
            icon = row.findChild(QLabel, "FolderTypeIcon")
            assert icon is not None
            assert icon.pixmap() is not None and not icon.pixmap().isNull()
        assert "3 photos" in fv._photo_count_lbl.text()
        assert "1 doc" in fv._doc_count_lbl.text()
        assert "1 chunks" in fv._doc_count_lbl.text()

        # Remove both watched folders cleanly from the unified list
        monkeypatch.setattr(fv, "_confirm_remove_folders", lambda _names: True)
        fv._folder_list.item(0).setSelected(True)
        fv._remove_selected_folder()
        assert fv._folder_list.count() == 1

        fv._folder_list.item(0).setSelected(True)
        fv._remove_selected_folder()
        assert fv._folder_list.count() == 0
        assert "0 docs • 0 chunks" in fv._doc_count_lbl.text()
        assert "0 photos" in fv._photo_count_lbl.text()
        assert "0 photos • 0 docs" == win._meter_counts.text()
    finally:
        win.close()
        window_container.monitor.stop()


def test_folders_view_live_progress_poll_updates_counts_and_banner(
    qapp, window_container, tmp_path: Path
) -> None:
    """Regression test: _poll_live_progress updates per-panel doc/chunk progress bars and sidebar meter live."""
    docs_dir = tmp_path / "live_docs"
    docs_dir.mkdir()
    (docs_dir / "notes.txt").write_text("Quarterly budget and invoice summary for 2026.", encoding="utf-8")
    window_container.doc_pipeline.index_directory(docs_dir, recursive=True)

    win = SmartVaultWindow(window_container)
    try:
        fv = win.folders_view
        with window_container.doc_pipeline._lock:
            window_container.doc_pipeline._indexing = True
            window_container.doc_pipeline._processed = 1
            window_container.doc_pipeline._total_to_index = 4
            window_container.doc_pipeline._current_file = str(docs_dir / "notes.txt")

        fv._poll_live_progress()

        assert "1/4" in fv._doc_count_lbl.text()
        assert "1 chunks" in fv._doc_count_lbl.text()
        assert "notes.txt" in fv._doc_prog_lbl.text()
        assert fv._doc_prog_bar.maximum() == 4
        assert fv._doc_prog_bar.value() == 1
        assert "1 docs" in win._meter_counts.text()
    finally:
        with window_container.doc_pipeline._lock:
            window_container.doc_pipeline._indexing = False
            window_container.doc_pipeline._current_file = None
        win.close()


def test_photo_and_doc_indexing_run_in_parallel_independently(
    qapp, window_container, tmp_path: Path, monkeypatch
) -> None:
    """Regression test: Photo indexing and Document indexing must execute simultaneously on separate threads."""
    import threading
    import time

    photo_dir = tmp_path / "p_dir"
    doc_dir = tmp_path / "d_dir"
    photo_dir.mkdir()
    doc_dir.mkdir()

    # A 2-party barrier will ONLY succeed if both workers run concurrently at the exact same time!
    barrier = threading.Barrier(2, timeout=5.0)
    thread_ids: dict[str, int] = {}

    def _fake_photo_index(folder, recursive=True):
        thread_ids["photos"] = threading.get_ident()
        barrier.wait()
        return {"indexed": 2, "skipped": 0}

    def _fake_doc_index(folder, recursive=True):
        thread_ids["docs"] = threading.get_ident()
        barrier.wait()
        return {"indexed": 3, "skipped": 0, "failed": 0}

    monkeypatch.setattr(window_container.pipeline, "index_directory", _fake_photo_index)
    monkeypatch.setattr(window_container.doc_pipeline, "index_directory", _fake_doc_index)

    win = SmartVaultWindow(window_container)
    try:
        fv = win.folders_view
        fv.enqueue_folders([str(doc_dir)], "docs")
        fv.enqueue_folders([str(photo_dir)], "photos")

        # Both independent workers must be active at the same time
        assert len(fv._active_doc_workers) == 1
        assert len(fv._active_photo_workers) == 1

        deadline = time.monotonic() + 6.0
        while (fv._active_doc_workers or fv._active_photo_workers) and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

        assert not fv._active_doc_workers
        assert not fv._active_photo_workers
        assert "photos" in thread_ids and "docs" in thread_ids
        assert thread_ids["photos"] != thread_ids["docs"]
    finally:
        win.close()


def test_reconcile_worker_runs_photo_and_doc_reconcile_in_parallel(
    qapp, window_container, monkeypatch
) -> None:
    """Regression test: Re-sync All Folders runs Photo and Document reconciliation concurrently."""
    import threading
    import time

    barrier = threading.Barrier(2, timeout=5.0)
    tids: dict[str, int] = {}

    def _rec_photos():
        tids["photos"] = threading.get_ident()
        barrier.wait()
        return {"reconciled": 0}

    def _rec_docs():
        tids["docs"] = threading.get_ident()
        barrier.wait()
        return {"reconciled": 0}

    monkeypatch.setattr(window_container.reconciler, "reconcile_all_roots", _rec_photos)
    monkeypatch.setattr(window_container.doc_pipeline, "reconcile_all_roots", _rec_docs)

    win = SmartVaultWindow(window_container)
    try:
        fv = win.folders_view
        fv.reconcile_all()
        deadline = time.monotonic() + 6.0
        while fv._reconcile_worker is not None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

        assert fv._reconcile_worker is None
        assert "photos" in tids and "docs" in tids
        assert tids["photos"] != tids["docs"]
    finally:
        win.close()


def test_background_worker_survives_deleted_root_without_foreign_key_crash(
    test_container, sample_images_dir
) -> None:
    """Regression test: deleting a watched root while a file is queued must not crash sfs-index-worker."""
    canon_root = test_container.platform.normalize_path(sample_images_dir["root"])
    root = test_container.root_repo.add_root(canon_root, recursive=True)
    deleted_root_id = root.id

    test_container.pipeline.start_worker()
    try:
        # Remove the root first, then enqueue a stale event referencing the deleted root_id
        test_container.root_repo.remove_root(deleted_root_id, purge_files=True)
        test_container.pipeline.enqueue_path(sample_images_dir["sunset"], root_id=deleted_root_id, force=True)
        assert test_container.pipeline.wait_until_idle(timeout=5.0)

        # Worker thread must still be alive and zero orphan rows inserted
        assert test_container.pipeline._worker_thread is not None
        assert test_container.pipeline._worker_thread.is_alive()
        assert test_container.pipeline.get_status().total_indexed_files == 0
    finally:
        test_container.pipeline.stop_worker()


def test_sigint_handler_closes_window_and_triggers_quit(qapp, window_container) -> None:
    """Regression test: Ctrl+C (SIGINT & Win32 CTRL_C_EVENT) closes SmartVaultWindow and triggers quit."""
    import signal
    import sys
    import time

    from sfs.desktop.app import install_sigint_quit

    prev_handler = signal.getsignal(signal.SIGINT)
    win = SmartVaultWindow(window_container)
    win.show()
    quit_called = {"value": False}

    timer, interrupted, handler = install_sigint_quit(
        qapp,
        win,
        interval_ms=20,
        on_quit=lambda: quit_called.__setitem__("value", True),
        enable_win32_console_handler=True,
    )
    try:
        if sys.platform == "win32":
            win32_cb = getattr(timer, "_win32_ctrl_handler", None)
            assert win32_cb is not None
            # Simulate native Windows CTRL_C_EVENT (0) from PowerShell/CMD
            assert bool(win32_cb(0)) is True
        else:
            handler(signal.SIGINT, None)
        assert interrupted["flag"] is True

        deadline = time.monotonic() + 2.0
        while not quit_called["value"] and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)

        assert quit_called["value"] is True
        assert not win.isVisible()
    finally:
        timer.stop()
        signal.signal(signal.SIGINT, prev_handler)
        win.close()


def test_sigint_watchdog_does_not_force_exit_during_window_cleanup(qapp, monkeypatch) -> None:
    """Regression test: the watchdog must not interrupt orderly worker cleanup."""
    import signal

    from sfs.desktop.app import install_sigint_quit

    exited: list[int] = []
    cleanup_started = threading.Event()
    prev_handler = signal.getsignal(signal.SIGINT)

    class SlowWindow:
        def close(self) -> None:
            cleanup_started.set()
            time.sleep(0.12)

    monkeypatch.setattr("sfs.desktop.app.os._exit", exited.append)
    timer, _interrupted, handler = install_sigint_quit(
        qapp,
        SlowWindow(),  # type: ignore[arg-type]
        interval_ms=5,
        force_exit_delay_s=0.03,
        enable_win32_console_handler=False,
    )
    try:
        handler(signal.SIGINT, None)

        deadline = time.monotonic() + 1.0
        while timer.isActive() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.005)
        time.sleep(0.05)

        assert cleanup_started.is_set()
        assert exited == []
    finally:
        timer.stop()
        signal.signal(signal.SIGINT, prev_handler)


def test_pipeline_stop_worker_keeps_reference_until_thread_exits(window_container, tmp_path: Path) -> None:
    """Regression test: a timed-out worker join must not lose the running thread reference."""
    release_indexing = threading.Event()
    window_container.pipeline.index_file = lambda *_args, **_kwargs: release_indexing.wait(2.0)  # type: ignore[method-assign]
    window_container.pipeline.start_worker()
    window_container.pipeline.enqueue_path(tmp_path / "queued.jpg")
    worker_thread = window_container.pipeline._worker_thread

    try:
        with pytest.raises(TimeoutError, match="indexing worker did not stop"):
            window_container.pipeline.stop_worker(timeout=0.01)
        assert window_container.pipeline._worker_thread is worker_thread
        assert worker_thread is not None and worker_thread.is_alive()
    finally:
        release_indexing.set()
        window_container.pipeline.stop_worker()


def test_real_concurrent_photo_and_doc_indexing_writes_sqlite_cleanly(
    qapp, window_container, sample_images_dir, tmp_path: Path
) -> None:
    """Real end-to-end concurrency test: Photo and Doc pipelines write to SQLite simultaneously with zero mocks."""
    import time

    docs_dir = tmp_path / "real_docs"
    docs_dir.mkdir()
    (docs_dir / "invoice_1.txt").write_text("Monthly electricity invoice account 44551 total Rs 1200.", encoding="utf-8")
    (docs_dir / "invoice_2.md").write_text("# Rent Receipt\nPaid Rs 15000 for October 2026.", encoding="utf-8")

    window_container.monitor.start()
    win = SmartVaultWindow(window_container)
    try:
        fv = win.folders_view
        fv.enqueue_folders([str(docs_dir)], "docs")
        fv.enqueue_folders([str(sample_images_dir["root"])], "photos")

        deadline = time.monotonic() + 10.0
        while (fv._active_doc_workers or fv._active_photo_workers) and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

        assert not fv._active_doc_workers
        assert not fv._active_photo_workers
        assert fv._banner.property("error") is not True
        assert fv._folder_list.count() == 2
        assert win._meter_counts.text() == "3 photos • 2 docs"
        assert "3 photos" in fv._photo_count_lbl.text()
        assert "2 docs • 2 chunks" in fv._doc_count_lbl.text()
    finally:
        win.close()
        window_container.monitor.stop()


def test_error_reporting_surfaces_red_status_pill_and_error_banner(
    qapp, window_container, monkeypatch
) -> None:
    """Regression test: engine & worker failures must surface honestly in red instead of faking Ready."""
    import time

    win = SmartVaultWindow(window_container)
    try:
        # 1. Startup/engine error turns pill red with tooltip + red banner
        win.set_engine_error("Model startup error — Vision model: missing weights")
        assert win._status_pill.text() == "Error"
        assert win._status_pill.property("state") == "error"
        assert "missing weights" in win._status_pill.toolTip()
        assert win.folders_view._banner.property("error") is True
        assert "missing weights" in win.folders_view._banner_text.text()

        # 2. Failing background indexing worker surfaces red error banner
        def _boom(_folder, recursive=True):
            raise RuntimeError("disk permission denied")

        monkeypatch.setattr(window_container.doc_pipeline, "index_directory", _boom)
        win.folders_view.enqueue_folders(["C:/nonexistent_dir"], "docs")
        deadline = time.monotonic() + 5.0
        while win.folders_view._active_doc_workers and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

        assert win.folders_view._banner.property("error") is True
        assert "disk permission denied" in win.folders_view._banner_text.text()
    finally:
        win.close()


def test_removing_doc_folder_mid_indexing_cancels_loop_and_leaves_zero_orphan_chunks(
    window_container, tmp_path: Path
) -> None:
    """Regression test: removing a document folder while indexing stops the loop and leaves 0 orphan chunks."""
    docs_dir = tmp_path / "cancel_docs"
    docs_dir.mkdir()
    for i in range(8):
        (docs_dir / f"doc_{i:02d}.txt").write_text(
            f"Document number {i} containing unique financial invoice content #{i * 100}.",
            encoding="utf-8",
        )

    processed_calls: list[int] = []

    def _on_progress(idx: int, total: int, fpath: Path, outcome: str) -> None:
        processed_calls.append(idx)
        if idx == 1:
            roots = window_container.doc_root_repo.list_roots()
            assert len(roots) == 1
            window_container.doc_pipeline.remove_root(roots[0].id)

    summary = window_container.doc_pipeline.index_directory(docs_dir, recursive=True, on_progress=_on_progress)
    assert summary.get("cancelled") == 1
    assert len(processed_calls) == 1  # Stopped right after file 1, did not process remaining 7
    assert window_container.doc_repo.count_files() == 0
    assert window_container.doc_repo.count_chunks() == 0


def test_removing_photo_folder_mid_indexing_cancels_remaining_batches(
    window_container, sample_images_dir
) -> None:
    """Regression test: cancelling a photo root mid-indexing stops remaining batches and leaves 0 files."""
    processed_calls: list[int] = []

    def _on_progress(completed: int, total: int, fpath: Path, outcome: str) -> None:
        processed_calls.append(completed)
        if completed == 1:
            roots = window_container.root_repo.list_roots()
            assert len(roots) == 1
            window_container.pipeline.cancel_root(roots[0].id)
            window_container.root_repo.remove_root(roots[0].id, purge_files=True)

    summary = window_container.pipeline.index_directory(
        sample_images_dir["root"],
        recursive=True,
        batch_size=1,
        on_progress=_on_progress,
    )
    assert summary.get("cancelled") == 1
    assert len(processed_calls) == 1
    assert window_container.pipeline.get_status().total_indexed_files == 0


def test_docs_index_smallest_files_first_and_caps_huge_file_chunks(
    window_container, tmp_path: Path
) -> None:
    """Regression test: small docs index before huge files, and huge files are capped at doc_max_chunks_per_file."""
    docs_dir = tmp_path / "ordered_docs"
    docs_dir.mkdir()

    # Alphabetically first ("00_huge.txt") but huge (~5,000 words); small ("zz_tiny.txt") is alphabetically last
    huge_text = " ".join(f"chapter word{i}" for i in range(5000))
    (docs_dir / "00_huge.txt").write_text(huge_text, encoding="utf-8")
    (docs_dir / "zz_tiny.txt").write_text("Small electricity receipt invoice 2026.", encoding="utf-8")

    window_container.settings.doc_max_chunks_per_file = 5
    seen_order: list[str] = []

    def _on_progress(idx: int, total: int, fpath: Path, outcome: str) -> None:
        seen_order.append(fpath.name)

    summary = window_container.doc_pipeline.index_directory(docs_dir, recursive=True, on_progress=_on_progress)
    assert summary["indexed"] == 2
    assert seen_order == ["zz_tiny.txt", "00_huge.txt"]
    # 1 chunk for tiny file + capped 5 chunks for huge file = 6 total chunks (not 20+)
    assert window_container.doc_repo.count_chunks() == 6


def test_independent_safe_pause_and_resume_for_photos_and_docs(
    window_container, sample_images_dir, tmp_path: Path
) -> None:
    """Regression test: pausing Docs parks it cleanly without blocking Photos, and Resume finishes all docs."""
    import threading
    import time

    docs_dir = tmp_path / "pause_docs"
    docs_dir.mkdir()
    for i in range(5):
        (docs_dir / f"file_{i}.txt").write_text(f"Invoice item {i} for pause/resume test.", encoding="utf-8")

    paused_after_first = threading.Event()
    processed_docs: list[int] = []
    doc_result: dict[str, int] = {}

    def _on_doc_progress(idx: int, total: int, fpath: Path, outcome: str) -> None:
        processed_docs.append(idx)
        if idx == 1:
            window_container.doc_pipeline.pause()
            paused_after_first.set()

    def _run_docs() -> None:
        doc_result.update(
            window_container.doc_pipeline.index_directory(docs_dir, recursive=True, on_progress=_on_doc_progress)
        )

    t = threading.Thread(target=_run_docs, daemon=True)
    t.start()
    assert paused_after_first.wait(timeout=5.0)
    time.sleep(0.2)

    # Docs is paused at 1 file; Photos is completely unaffected and indexes immediately!
    assert window_container.doc_pipeline.is_paused is True
    assert window_container.pipeline.is_paused is False
    assert len(processed_docs) == 1

    photo_summary = window_container.pipeline.index_directory(sample_images_dir["root"], recursive=True)
    assert photo_summary["indexed"] == 3
    assert len(processed_docs) == 1  # Docs stayed safely parked while Photos ran

    # Resume Docs -> finishes remaining 4 files cleanly
    window_container.doc_pipeline.resume()
    t.join(timeout=5.0)
    assert not t.is_alive()
    assert doc_result.get("indexed") == 5
    assert window_container.doc_repo.count_files() == 5


def test_folders_view_pause_buttons_and_cancel_while_paused(
    qapp, window_container, tmp_path: Path
) -> None:
    """Regression test: Pause/Resume UI buttons toggle independently, and deleting a paused folder exits cleanly."""
    import threading

    win = SmartVaultWindow(window_container)
    try:
        fv = win.folders_view
        assert fv._btn_pause_photos.text() == "Pause"
        assert fv._btn_pause_docs.text() == "Pause"

        # Pause Photos only
        fv._btn_pause_photos.click()
        assert window_container.pipeline.is_paused is True
        assert window_container.doc_pipeline.is_paused is False
        assert fv._btn_pause_photos.text() == "Resume"
        assert fv._btn_pause_docs.text() == "Pause"

        # Resume Photos, Pause Docs only
        fv._btn_pause_photos.click()
        fv._btn_pause_docs.click()
        assert window_container.pipeline.is_paused is False
        assert window_container.doc_pipeline.is_paused is True
        assert fv._btn_pause_docs.text() == "Resume"

        # Verify cancelling a paused doc folder exits immediately without deadlocking
        docs_dir = tmp_path / "paused_cancel_docs"
        docs_dir.mkdir()
        (docs_dir / "a.txt").write_text("First file content.", encoding="utf-8")
        (docs_dir / "b.txt").write_text("Second file content.", encoding="utf-8")

        out: dict[str, int] = {}
        t = threading.Thread(
            target=lambda: out.update(window_container.doc_pipeline.index_directory(docs_dir, recursive=True)),
            daemon=True,
        )
        t.start()

        # Wait until root is registered, then remove it while paused
        import time

        deadline = time.monotonic() + 3.0
        while not window_container.doc_root_repo.list_roots() and time.monotonic() < deadline:
            time.sleep(0.02)
        roots = window_container.doc_root_repo.list_roots()
        assert len(roots) == 1
        window_container.doc_pipeline.remove_root(roots[0].id)

        t.join(timeout=3.0)
        assert not t.is_alive()
        assert out.get("cancelled") == 1
        assert window_container.doc_repo.count_files() == 0
        assert window_container.doc_repo.count_chunks() == 0
    finally:
        window_container.pipeline.resume()
        window_container.doc_pipeline.resume()
        win.close()


def test_double_clicking_graphical_folder_opens_windows_explorer(
    qapp, window_container, tmp_path: Path, monkeypatch
) -> None:
    """Regression test: double-clicking a graphical folder item opens that folder in File Explorer."""
    from sfs.desktop.views import folders_view as fv_mod

    docs_dir = tmp_path / "MyInvoices"
    docs_dir.mkdir()
    (docs_dir / "bill.txt").write_text("Utility invoice 2026.", encoding="utf-8")
    window_container.doc_pipeline.index_directory(docs_dir, recursive=True)

    opened_paths: list[str] = []
    monkeypatch.setattr(fv_mod, "open_folder_in_explorer", lambda p: (opened_paths.append(p), True)[1])

    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        item = win.folders_view._folder_list.item(0)
        assert item is not None
        assert item.text() == "MyInvoices"
        win.folders_view._on_folder_double_clicked(item)
        assert len(opened_paths) == 1
        assert Path(opened_paths[0]).resolve() == docs_dir.resolve()
    finally:
        win.close()


def test_folders_view_auto_starts_progress_timer_for_startup_reconciliation(
    qapp, window_container
) -> None:
    """Regression test: reopening app while startup reconciliation indexes docs must auto-start live polling."""
    with window_container.doc_pipeline._lock:
        window_container.doc_pipeline._indexing = True
        window_container.doc_pipeline._processed = 12
        window_container.doc_pipeline._total_to_index = 40
        window_container.doc_pipeline._current_file = "report.pdf"

    win = SmartVaultWindow(window_container)
    try:
        fv = win.folders_view
        assert fv._progress_timer.isActive()
        assert "12/40" in fv._doc_prog_lbl.text()

        # Once startup reconciliation finishes, polling stops cleanly
        with window_container.doc_pipeline._lock:
            window_container.doc_pipeline._indexing = False
            window_container.doc_pipeline._current_file = None
            window_container.doc_pipeline._total_to_index = 0
        fv._poll_live_progress()
        assert not fv._progress_timer.isActive()
    finally:
        with window_container.doc_pipeline._lock:
            window_container.doc_pipeline._indexing = False
        win.close()


def test_home_has_no_duplicate_recent_search_strip(qapp, window_container) -> None:
    """Home uses the embedded live results area instead of the retired Recent Searches strip."""
    win = SmartVaultWindow(window_container)
    try:
        hv = win.home_view
        assert hv._page_scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert not hasattr(hv, "_recent_scroll")
        assert hv._results_view is win.find_view
    finally:
        win.close()


def test_unified_single_sink_indexes_multiple_folders_simultaneously_for_photos_and_docs(
    qapp, window_container, tmp_path: Path
) -> None:
    """Dropping multiple mixed folders onto the single sink indexes photos & docs across all folders concurrently."""
    import time

    from PIL import Image

    dir_a = tmp_path / "FolderA"
    dir_b = tmp_path / "FolderB"
    dir_a.mkdir()
    dir_b.mkdir()

    # Each folder has BOTH a real photo (> 512 bytes) and a real document
    from PIL import ImageDraw

    im_a = Image.new("RGB", (200, 200), color=(200, 60, 40))
    ImageDraw.Draw(im_a).ellipse((20, 20, 180, 180), fill=(255, 220, 80), outline=(10, 20, 30), width=4)
    im_a.save(dir_a / "sunset_a.png", "PNG")
    (dir_a / "notes_a.txt").write_text("Quarterly engineering report alpha 2026.", encoding="utf-8")

    im_b = Image.new("RGB", (200, 200), color=(40, 100, 200))
    ImageDraw.Draw(im_b).rectangle((30, 30, 170, 170), fill=(80, 210, 190), outline=(255, 255, 255), width=4)
    im_b.save(dir_b / "ocean_b.png", "PNG")
    (dir_b / "notes_b.txt").write_text("Annual travel itinerary beta 2026.", encoding="utf-8")

    window_container.monitor.start()
    win = SmartVaultWindow(window_container)
    try:
        # Dropping onto Home goes straight to Folder Watch with NO modal popup
        win._on_folders_dropped_on_home([str(dir_a), str(dir_b)])
        assert win._crumb_lbl.text() == "Folder Watch"
        fv = win.folders_view

        # Multiple folder workers (2 photo + 2 doc) launched simultaneously
        deadline = time.monotonic() + 12.0
        while (fv._active_photo_workers or fv._active_doc_workers) and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

        assert not fv._active_photo_workers
        assert not fv._active_doc_workers
        assert fv._folder_list.count() == 2
        assert win._meter_counts.text() == "2 photos • 2 docs"
    finally:
        win.close()
        window_container.monitor.stop()


def test_publish_labels_documents_folder_watch_and_coming_soon_tabs(qapp, test_container) -> None:
    """Verify publishing UI labels: Documents, Folder Watch, and Coming Soon on Collections & Organize."""
    from PySide6.QtWidgets import QLabel

    win = SmartVaultWindow(test_container)
    try:
        nav_labels = {button.label() for button, _icon in win._nav_buttons.values()}
        assert "Home" in nav_labels
        assert not nav_labels.intersection({"Find", "Documents", "Images"})
        assert win._nav_buttons["folders"][0].label() == "Folder Watch"
        assert win.find_view._docs_col_title.text() == "Documents"

        win.navigate_to("docs")
        assert win._crumb_lbl.text() == "Home"

        win.navigate_to("folders")
        assert win._crumb_lbl.text() == "Folder Watch"

        win.navigate_to("collections")
        col_texts = " ".join(lbl.text() for lbl in win._page_widgets["collections"].findChildren(QLabel))
        assert "Coming Soon" in col_texts

        win.navigate_to("settings")
        set_texts = " ".join(lbl.text() for lbl in win._page_widgets["settings"].findChildren(QLabel))
        assert "Settings" in set_texts
        assert "Resource Profile" in set_texts or "Indexing Resource Management" in set_texts
    finally:
        win.close()


def test_folder_watch_truthful_status_transitions(qapp, window_container, tmp_path: Path) -> None:
    """T001: Folder row & summary status reflect real idle, indexing, paused, error, and indexed states."""
    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        empty_dir = tmp_path / "EmptyFolder"
        empty_dir.mkdir()
        window_container.root_repo.add_root(str(empty_dir))
        fv.refresh_lists()

        item = fv._folder_list.item(0)
        row = fv._folder_list.itemWidget(item)
        assert row is not None
        status = row._status_badge

        # 1. Empty never-indexed root must NOT claim "Up to date" or "Just now"
        assert status.text() == "Not indexed"
        assert status.property("state") == "idle"
        assert fv._summary_sync._value_label.text() == "Never"
        assert fv._summary_sync._value_label.text() != "Just now"

        # 2. Active indexing state
        fake_worker = object()
        norm = os.path.normcase(os.path.normpath(str(empty_dir)))
        fv._active_photo_workers.add(fake_worker)
        fv._active_photo_roots[fake_worker] = norm
        fv._update_count_labels()
        assert status.text() == "Indexing..."
        assert status.property("state") == "indexing"
        assert fv._summary_sync._value_label.text() == "Indexing"

        # 3. Paused state while worker active
        window_container.pipeline.pause()
        fv._update_count_labels()
        assert status.text() == "Paused"
        assert status.property("state") == "paused"
        assert fv._summary_sync._value_label.text() == "Paused"
        window_container.pipeline.resume()

        # 4. Error state on worker failure
        fv._on_photo_failed(fake_worker, "Permission denied")
        assert status.text() == "Needs attention"
        assert status.property("state") == "error"
        assert "Permission denied" in status.toolTip()
        assert fv._summary_sync._value_label.text() == "Error"

        # 5. Real indexed document produces truthful "Indexed" state
        doc_dir = tmp_path / "DocsFolder"
        doc_dir.mkdir()
        (doc_dir / "notes.txt").write_text("Quarterly budget summary for 2026.", encoding="utf-8")
        window_container.doc_pipeline.index_directory(doc_dir, recursive=True)
        fv._last_sync_error = None
        fv.refresh_lists()
        doc_item = next(
            fv._folder_list.item(i)
            for i in range(fv._folder_list.count())
            if fv._folder_list.item(i).text() == doc_dir.name
        )
        doc_row = fv._folder_list.itemWidget(doc_item)
        assert doc_row._status_badge.text() == "Indexed"
        assert doc_row._status_badge.property("state") == "ready"
        assert fv._summary_sync._value_label.text() == "Indexed"
    finally:
        win.close()


def test_folder_watch_bidirectional_selection_sync_mouse_and_keyboard(
    qapp, window_container, tmp_path: Path
) -> None:
    """T002: Checkbox, QListWidget selection, row highlight, selected count, and Remove state stay synced."""
    from PySide6.QtGui import QKeyEvent

    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        dir_a = tmp_path / "Alpha"
        dir_b = tmp_path / "Beta"
        dir_a.mkdir()
        dir_b.mkdir()
        window_container.root_repo.add_root(str(dir_a))
        window_container.root_repo.add_root(str(dir_b))
        fv.refresh_lists()

        item_a = fv._folder_list.item(0)
        item_b = fv._folder_list.item(1)
        row_a = fv._folder_list.itemWidget(item_a)
        row_b = fv._folder_list.itemWidget(item_b)

        # Row selection -> syncs checkbox, row style, count, Remove button
        item_a.setSelected(True)
        qapp.processEvents()
        assert row_a._checkbox.isChecked() is True
        assert row_a.property("selected") is True
        assert fv._selection_lbl.text() == "1 selected"
        assert fv._btn_remove.isEnabled()

        # Checkbox toggle -> syncs QListWidget selection & count
        row_b._checkbox.setChecked(True)
        qapp.processEvents()
        assert item_b.isSelected() is True
        assert row_b.property("selected") is True
        assert fv._selection_lbl.text() == "2 selected"

        # Keyboard Space on current item -> toggles selection & checkbox off without clearing other rows
        from PySide6.QtCore import QItemSelectionModel

        fv._folder_list.setCurrentItem(item_a, QItemSelectionModel.SelectionFlag.NoUpdate)
        ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
        fv._folder_list.keyPressEvent(ev)
        qapp.processEvents()
        assert item_a.isSelected() is False
        assert row_a._checkbox.isChecked() is False
        assert row_a.property("selected") is False
        assert fv._selection_lbl.text() == "1 selected"

        # Uncheck remaining checkbox -> count returns to 0 and Remove disables
        row_b._checkbox.setChecked(False)
        qapp.processEvents()
        assert item_b.isSelected() is False
        assert fv._selection_lbl.text() == "0 selected"
        assert not fv._btn_remove.isEnabled()
    finally:
        win.close()


def test_folder_watch_removes_inert_toolbar_and_row_controls(
    qapp, window_container, tmp_path: Path
) -> None:
    """T003: Dead List/Grid, Last Updated, and row '...' controls are not rendered."""
    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        folder = tmp_path / "CleanFolder"
        folder.mkdir()
        window_container.root_repo.add_root(str(folder))
        fv.refresh_lists()

        assert not hasattr(fv, "_view_list_btn")
        assert not hasattr(fv, "_view_grid_btn")
        assert not hasattr(fv, "_sort_btn")
        button_texts = [btn.text() for btn in fv.findChildren(QPushButton)]
        button_names = [btn.accessibleName() for btn in fv.findChildren(QPushButton)]
        assert "Last Updated" not in button_texts
        assert "..." not in button_texts
        assert "List view" not in button_names
        assert "Grid view" not in button_names
    finally:
        win.close()


def test_folder_watch_removal_confirmation_cancel_and_confirm_preserves_source_files(
    qapp, window_container, tmp_path: Path, monkeypatch
) -> None:
    """T004: Removing watched roots requires confirmation; Cancel is harmless; Confirm keeps disk files."""
    from PySide6.QtWidgets import QDialog

    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        folder = tmp_path / "ImportantDocs"
        folder.mkdir()
        source_file = folder / "tax_return.txt"
        source_file.write_text("Annual tax summary 2026.", encoding="utf-8")
        window_container.doc_pipeline.index_directory(folder, recursive=True)
        fv.refresh_lists()
        assert fv._folder_list.count() == 1
        assert window_container.doc_pipeline.get_status().total_docs == 1

        # Verify confirmation dialog explicitly promises source files stay untouched
        dlg = fv._build_remove_confirmation_dialog([folder.name])
        dlg_text = " ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
        assert "not be deleted" in dlg_text.lower()
        assert folder.name in dlg_text

        # Select row and Cancel removal -> root, index, and source file remain intact
        item = fv._folder_list.item(0)
        item.setSelected(True)
        qapp.processEvents()
        monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
        fv._remove_selected_folder()
        assert fv._folder_list.count() == 1
        assert len(window_container.doc_root_repo.list_roots()) == 1
        assert window_container.doc_pipeline.get_status().total_docs == 1
        assert source_file.exists()

        # Confirm removal -> root and index entries disappear, source file on disk still exists
        monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        fv._remove_selected_folder()
        assert fv._folder_list.count() == 0
        assert window_container.doc_root_repo.list_roots() == []
        assert window_container.doc_pipeline.get_status().total_docs == 0
        assert fv._selection_lbl.text() == "0 selected"
        assert not fv._btn_remove.isEnabled()
        assert source_file.exists()
        assert source_file.read_text(encoding="utf-8") == "Annual tax summary 2026."
    finally:
        win.close()


def test_folders_view_busy_state_syncs_with_live_doc_indexing_and_row_status(
    qapp, window_container, tmp_path: Path
) -> None:
    """Regression: background doc indexing (e.g. startup reconcile) must sync both row badge and top-bar pill."""
    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("folders")
        fv = win.folders_view

        docs_dir = tmp_path / "WatchDocs"
        docs_dir.mkdir()
        doc_file = docs_dir / "lecture.txt"
        doc_file.write_text("Distributed systems lecture notes.\n", encoding="utf-8")
        window_container.doc_root_repo.add_root(str(docs_dir))
        fv.refresh_lists()

        emitted: list[tuple[bool, str]] = []
        fv.busy_changed.connect(lambda busy, label: emitted.append((busy, label)))

        # Simulate background startup reconciliation running inside doc_pipeline (no FoldersView worker)
        window_container.doc_pipeline._indexing = True
        window_container.doc_pipeline._current_file = str(doc_file)
        window_container.doc_pipeline._total_to_index = 5
        window_container.doc_pipeline._processed = 2
        fv._update_count_labels()

        row = fv._folder_list.itemWidget(fv._folder_list.item(0))
        assert row is not None
        assert row._status_badge.text() == "Indexing..."
        assert emitted and emitted[-1] == (True, "Indexing Docs...")

        # Once background indexing finishes, both revert cleanly to Ready
        window_container.doc_pipeline._indexing = False
        window_container.doc_pipeline._current_file = None
        window_container.doc_pipeline._total_to_index = 0
        window_container.doc_pipeline._processed = 0
        fv._update_count_labels()
        assert emitted[-1] == (False, "Ready")
    finally:
        win.close()


def test_theme_follows_system_and_toggles_between_light_and_dark(qapp, window_container) -> None:
    """Theme supports both light and dark stylesheets and persists user toggle in system_meta."""
    from sfs.desktop.design import COLORS, DARK_COLORS

    win = SmartVaultWindow(window_container)
    try:
        assert win.apply_theme("dark") == "dark"
        assert DARK_COLORS.bg in win.styleSheet()
        assert window_container.db.get_meta("ui_theme") == "dark"

        assert win.apply_theme("light") == "light"
        assert COLORS.bg in win.styleSheet()
        assert window_container.db.get_meta("ui_theme") == "light"

        win.toggle_theme()
        assert win._resolved_theme == "dark"
    finally:
        win.close()


def test_onboarding_tutorial_steps_cover_folders_ocr_modes_and_filters(qapp, window_container) -> None:
    """Spotlight visual guide welcomes the user, switches pages, and highlights real target widgets."""
    win = SmartVaultWindow(window_container)
    try:
        win.show()
        qapp.processEvents()
        overlay = win.show_onboarding_dialog()
        qapp.processEvents()

        assert overlay.step_count == 6
        assert overlay.current_step == 0
        assert overlay.highlight_rect is None  # Welcome step dims the whole window with no cutout

        # Step 1 -> Folder Watch (+ Add Folder highlighted)
        overlay.go_next()
        qapp.processEvents()
        assert overlay.current_step == 1
        assert overlay.highlight_rect is not None

        # Step 2 -> Folder Watch (OCR checkbox highlighted)
        overlay.go_next()
        qapp.processEvents()
        assert overlay.current_step == 2
        assert "ocr" in overlay._body_lbl.text().lower()
        assert "background" in overlay._body_lbl.text().lower()
        assert overlay.highlight_rect is not None

        # Step 3 -> Home (Filename vs What was in the file)
        overlay.go_next()
        qapp.processEvents()
        assert "filename" in overlay._body_lbl.text().lower()
        assert "what was in the file" in overlay._body_lbl.text().lower()

        # Step 4 -> Home (Filters), Step 5 -> Settings (Resource Profile)
        overlay.go_next()
        qapp.processEvents()
        assert "filter" in overlay._title_lbl.text().lower()
        overlay.go_next()
        qapp.processEvents()
        assert "settings" in overlay._title_lbl.text().lower()

        # Finish marks onboarding_completed = "1"
        overlay.go_next()
        qapp.processEvents()
        assert window_container.db.get_meta("onboarding_completed") == "1"
    finally:
        win.close()


def test_settings_tab_updates_theme_resource_profile_and_ocr(qapp, window_container) -> None:
    """Settings tab replaces Organize and persists theme, resource profile, and OCR toggle."""
    win = SmartVaultWindow(window_container)
    try:
        assert "settings" in win._nav_buttons
        assert "organize" not in win._nav_buttons
        win.navigate_to("settings")
        sv = win.settings_view

        # Switch resource profile to 'light'
        idx_light = sv._profile_combo.findData("light")
        sv._profile_combo.setCurrentIndex(idx_light)
        assert window_container.settings.resource_profile == "light"
        assert window_container.settings.ingest_batch_size == 8
        assert window_container.db.get_meta("resource_profile") == "light"

        # Switch theme to 'dark'
        idx_dark = sv._theme_combo.findData("dark")
        sv._theme_combo.setCurrentIndex(idx_dark)
        assert win._resolved_theme == "dark"
        assert window_container.db.get_meta("ui_theme") == "dark"

        # Toggle OCR on and verify Folder Watch checkbox stays in sync
        sv._chk_ocr.setChecked(True)
        assert window_container.settings.doc_ocr_images_enabled is True
        assert window_container.db.get_meta("doc_ocr_images_enabled") == "1"
        assert win.folders_view._chk_ocr_images.isChecked() is True
    finally:
        win.close()


def test_pause_state_and_incomplete_folder_status_persist_across_restarts(
    qapp, tmp_path: Path
) -> None:
    """Regression: Pause survives restart, and an interrupted/paused folder never lies and claims 'Indexed'."""
    from sfs.config import Settings
    from sfs.container import SfsContainer
    from tests.conftest import CountingVisionEmbedder, NoOpOcrBackend
    from tests.test_docs_ocr import MockTextEmbedder

    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    docs_dir = tmp_path / "PartialFolder"
    docs_dir.mkdir()
    (docs_dir / "a.txt").write_text("First document.\n", encoding="utf-8")

    # Session 1: index 1 file, then simulate mid-indexing interruption + user Pause
    c1 = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=NoOpOcrBackend(),
    )
    win1 = SmartVaultWindow(c1)
    try:
        c1.doc_pipeline.index_directory(docs_dir)
        win1.folders_view.refresh_lists()
        win1.folders_view._set_folder_state(str(docs_dir), "indexing")
        win1.folders_view._toggle_pause_docs()
        assert c1.db.get_meta("docs_paused") == "1"
    finally:
        win1.close()
        c1.close()

    # Session 2: reopen on the same DB — docs stay paused, and folder truthfully shows Paused (NOT Indexed!)
    c2 = SfsContainer(
        settings=settings,
        vision_embedder=CountingVisionEmbedder(),
        text_embedder=MockTextEmbedder(),
        ocr_backend=NoOpOcrBackend(),
    )
    win2 = SmartVaultWindow(c2)
    try:
        assert c2.doc_pipeline.is_paused is True
        win2.folders_view.refresh_lists()
        row = win2.folders_view._folder_list.itemWidget(win2.folders_view._folder_list.item(0))
        assert row is not None
        assert row._status_badge.text() == "Paused"

        # If unpaused without finishing, it truthfully shows Incomplete (never green Indexed)
        win2.folders_view._toggle_pause_docs()
        assert c2.db.get_meta("docs_paused") == "0"
        assert row._status_badge.text() == "Incomplete"
    finally:
        win2.close()
        c2.close()


def test_close_auto_pauses_active_indexing_and_reopen_prompts_resume(
    qapp, window_container, monkeypatch
) -> None:
    """Closing the window during active indexing auto-pauses; reopening prompts to check recent files and resume."""
    from PySide6.QtWidgets import QDialog

    win = SmartVaultWindow(window_container)
    try:
        # Simulate active indexing when the user closes the window
        window_container.doc_pipeline._indexing = True
        win.close()

        assert window_container.db.get_meta("photos_paused") == "1"
        assert window_container.db.get_meta("docs_paused") == "1"
        assert window_container.db.get_meta("auto_paused_on_close") == "1"
    finally:
        window_container.doc_pipeline._indexing = False

    # Reopen window and accept the "Continue Indexing?" prompt -> triggers reconcile_all (recent files first)
    win2 = SmartVaultWindow(window_container)
    reconcile_called = {"count": 0}
    monkeypatch.setattr(
        win2.folders_view,
        "reconcile_all",
        lambda: reconcile_called.__setitem__("count", reconcile_called["count"] + 1),
    )
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    try:
        assert win2.prompt_resume_indexing() is True
        assert window_container.db.get_meta("auto_paused_on_close") == "0"
        assert reconcile_called["count"] == 1
    finally:
        win2.close()


def test_folder_watch_tab_switch_stays_fast_with_10k_rows(
    qapp, window_container, tmp_path: Path
) -> None:
    """Scale regression: switching to Folder Watch with 10,000 indexed rows must stay fast (<250ms)."""
    import time

    photos_dir = tmp_path / "BigLibrary"
    photos_dir.mkdir()
    root = window_container.root_repo.add_root(str(photos_dir))
    with window_container.db.transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO contents(content_hash, dhash, size_bytes, width, height, embedding_f16, indexed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("dummy_hash_10k", 0, 1024, 640, 480, b"\x00" * 32, "2026-12-14T00:00:00+00:00"),
        )
        cid = int(cur.lastrowid)
        base = str(photos_dir)
        rows = [
            (
                root.id,
                cid,
                f"{base}\\img_{i:05d}.jpg",
                base,
                f"img_{i:05d}.jpg",
                ".jpg",
                1024,
                1_700_000_000_000_000_000 + i,
            )
            for i in range(10_000)
        ]
        conn.executemany(
            """
            INSERT INTO files(root_id, content_id, path, parent_dir, filename, ext, size_bytes, mtime_ns)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    win = SmartVaultWindow(window_container)
    try:
        win.navigate_to("home")
        t0 = time.perf_counter()
        win.navigate_to("folders")
        qapp.processEvents()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert win.folders_view._folder_list.count() == 1
        assert elapsed_ms < 500.0, f"Folder Watch tab switch with 10k rows took {elapsed_ms:.1f}ms"
    finally:
        win.close()


def test_unified_frameless_top_bar_controls(qapp, window_container) -> None:
    """Window uses a unified frameless top bar with integrated minimize/maximize/close controls."""
    win = SmartVaultWindow(window_container)
    try:
        assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
        assert win._btn_minimize.toolTip() == "Minimize"
        assert win._btn_maximize.toolTip() == "Maximize"
        assert win._btn_close.toolTip() == "Close"

        win._toggle_maximize()
        qapp.processEvents()
        assert win.isMaximized()
        assert win._btn_maximize.toolTip() == "Restore"

        win._toggle_maximize()
        qapp.processEvents()
        assert not win.isMaximized()
        assert win._btn_maximize.toolTip() == "Maximize"
    finally:
        win.close()


def test_theme_toggle_updates_nav_icons_and_single_font_family(qapp, window_container) -> None:
    """Theme changes refresh nav/view icons, and the whole app uses one single resolved UI font."""
    from sfs.desktop.design.tokens import resolve_ui_font_family

    win = SmartVaultWindow(window_container)
    try:
        expected_family = resolve_ui_font_family()
        assert qapp.font().family() == expected_family
        assert f'font-family: "{expected_family}"' in win.styleSheet()

        win.apply_theme("dark", persist=False)
        for btn, _icon in win._nav_buttons.values():
            assert btn._theme == "dark"
        assert win.home_view._resolved_theme == "dark"

        win.apply_theme("light", persist=False)
        for btn, _icon in win._nav_buttons.values():
            assert btn._theme == "light"
        assert win.home_view._resolved_theme == "light"
    finally:
        win.close()


def test_filter_dropdown_uses_distinct_file_explorer_icons(qapp, window_container) -> None:
    """Filter dropdown items use relevant Windows File Explorer / Fluent icons, not all identical."""
    win = SmartVaultWindow(window_container)
    try:
        combo = win.find_view._mode_combo
        assert combo.count() >= 8
        icon_keys = {}
        for idx in range(combo.count()):
            mode_key = str(combo.itemData(idx))
            ic = combo.itemIcon(idx)
            assert not ic.isNull(), f"Missing icon for {mode_key}"
            icon_keys[mode_key] = ic.cacheKey()
        for distinct_key in ("documents", "images", "pdf", "docx", "pptx", "text", "ocr"):
            assert icon_keys[distinct_key] != icon_keys["all"], f"{distinct_key} reused 'all' filter icon"
    finally:
        win.close()


def test_spotlight_guide_cards_fit_without_clipping_and_checkbox_styles(qapp, window_container) -> None:
    """Every spotlight guide card fits its wrapped text cleanly and dark/light checkboxes are styled."""
    from sfs.desktop.design.stylesheet import build_stylesheet

    assert "QCheckBox::indicator:checked" in build_stylesheet("dark")
    assert "checkbox_check_dark.svg" in build_stylesheet("dark")
    assert "checkbox_check_light.svg" in build_stylesheet("light")

    win = SmartVaultWindow(window_container)
    try:
        win.resize(1180, 760)
        win.show()
        qapp.processEvents()
        overlay = win.show_onboarding_dialog()
        for step_idx in range(overlay.step_count):
            overlay.show_step(step_idx)
            qapp.processEvents()
            hfw = overlay._card.heightForWidth(overlay._card.width())
            assert overlay._card.height() >= hfw, f"Guide step {step_idx + 1} clipped: {overlay._card.height()} < {hfw}"
        overlay._skip()
    finally:
        win.close()
