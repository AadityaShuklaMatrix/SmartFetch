"""Standalone PySide6 SmartVault Desktop Window entry point."""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import QApplication

from sfs.__version__ import APP_NAME, APP_SLUG, __version__
from sfs.config import Settings
from sfs.container import SfsContainer
from sfs.desktop.main_window import SmartVaultWindow
from sfs.desktop.platform_win import (
    SingleInstanceGuard,
    configure_file_logging,
    load_app_icon,
    set_windows_app_id,
)
from sfs.desktop.workers import IdleModelManager, shutdown_indexing_workers
from sfs.platform.hf_env import ensure_windowed_stdio_and_hf_env

logger = logging.getLogger(__name__)


def _install_win32_ctrl_c_handler(on_ctrl_c) -> object | None:
    """Register a native Windows SetConsoleCtrlHandler so Ctrl+C fires even inside Qt's Win32 loop."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        @handler_type
        def _ctrl_handler(ctrl_type: int) -> bool:
            # 0 = CTRL_C_EVENT, 1 = CTRL_BREAK_EVENT, 2 = CTRL_CLOSE_EVENT
            if ctrl_type in (0, 1, 2):
                on_ctrl_c()
                return True
            return False

        set_console_handler = ctypes.windll.kernel32.SetConsoleCtrlHandler
        set_console_handler.argtypes = [handler_type, wintypes.BOOL]
        set_console_handler.restype = wintypes.BOOL
        if not set_console_handler(_ctrl_handler, True):
            raise ctypes.WinError()
        return _ctrl_handler  # Caller MUST keep reference alive so GC doesn't collect callback
    except (AttributeError, OSError, TypeError):
        logger.exception("Could not install the Windows console Ctrl+C handler")
        return None


def install_sigint_quit(
    app: QApplication,
    window: SmartVaultWindow,
    *,
    interval_ms: int = 100,
    on_quit=None,
    enable_win32_console_handler: bool = True,
    force_exit_delay_s: float = 0.6,
) -> tuple[QTimer, dict[str, bool], object]:
    """Wire SIGINT + Win32 Console Ctrl+C so terminal Ctrl+C always closes Qt and exits promptly."""
    interrupted = {"flag": False, "cleanup_started": False}

    def _trigger_interrupt() -> None:
        if interrupted["flag"]:
            return
        interrupted["flag"] = True
        if on_quit is None and force_exit_delay_s > 0:
            # Guarantee terminal exits even if Qt main thread or C++ ONNX is blocked
            def _force_exit() -> None:
                threading.Event().wait(force_exit_delay_s)
                if not interrupted["cleanup_started"]:
                    os._exit(130)

            threading.Thread(target=_force_exit, name="sfs-ctrlc-watchdog", daemon=True).start()

    def _handle_sigint(_signum, _frame) -> None:
        _trigger_interrupt()

    signal.signal(signal.SIGINT, _handle_sigint)
    win32_ref = _install_win32_ctrl_c_handler(_trigger_interrupt) if enable_win32_console_handler else None

    def _poll_sigint() -> None:
        if interrupted["flag"]:
            timer.stop()
            interrupted["cleanup_started"] = True
            window.close()
            if callable(on_quit):
                on_quit()
            else:
                app.quit()

    timer = QTimer()
    timer.setInterval(interval_ms)
    timer.timeout.connect(_poll_sigint)
    timer.start()
    # Keep win32_ref attached to timer so ctypes callback stays alive for the lifetime of the app
    timer._win32_ctrl_handler = win32_ref  # type: ignore[attr-defined]
    return timer, interrupted, _handle_sigint


def run_smartvault_window(data_dir: Path | None = None) -> int:
    """Launch the standalone resizable SmartVault PySide6 Desktop Window."""
    ensure_windowed_stdio_and_hf_env()
    set_windows_app_id()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(True)
    app_icon = load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    settings = Settings(data_dir=data_dir) if data_dir else Settings()
    settings.ensure_dirs()
    configure_file_logging(settings.data_dir)

    instance_guard = SingleInstanceGuard(f"{APP_SLUG}-{abs(hash(str(settings.data_dir.resolve())))}")
    if not instance_guard.try_acquire():
        logger.info("Another %s instance is already running; focused existing window.", APP_NAME)
        return 0

    container = SfsContainer(settings=settings)
    idle_mgr = IdleModelManager(container, idle_seconds=settings.idle_unload_seconds)

    container.pipeline.start_worker()
    container.monitor.start()

    class _StartupBridge(QObject):
        ready = Signal()
        warmup_failed = Signal(str)
        reconciled = Signal()
        reconcile_failed = Signal(str)

    bridge = _StartupBridge()
    window = SmartVaultWindow(container, idle_mgr)
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)

    def _bring_to_front() -> None:
        window.showNormal()
        window.raise_()
        window.activateWindow()

    instance_guard.activate_requested.connect(_bring_to_front)
    bridge.ready.connect(lambda: (window.set_engine_ready(True), window.refresh_counts()))
    bridge.warmup_failed.connect(window.set_engine_error)
    bridge.reconciled.connect(lambda: (window.refresh_counts(), window.folders_view.refresh_lists()))
    bridge.reconcile_failed.connect(window.folders_view.show_error)

    def _startup_bg() -> None:
        if settings.preload_models_on_startup:
            warmup_errors: list[str] = []

            def _warm_vision() -> None:
                preload_fn = getattr(container.vision_embedder, "preload_search_model", None)
                if callable(preload_fn):
                    try:
                        preload_fn()
                    except Exception as exc:
                        logger.exception("Vision model preload failed")
                        warmup_errors.append(f"Vision model: {exc}")

            def _warm_doc() -> None:
                ensure_doc_fn = getattr(container.text_embedder, "_ensure_loaded", None)
                if callable(ensure_doc_fn):
                    try:
                        ensure_doc_fn()
                    except Exception as exc:
                        logger.exception("Document text model preload failed")
                        warmup_errors.append(f"Document model: {exc}")

            _warm_vision()
            _warm_doc()

            if warmup_errors:
                bridge.warmup_failed.emit("Model startup error — " + "; ".join(warmup_errors))
            else:
                bridge.ready.emit()
        else:
            # Lazy on-demand loading: stay Ready immediately with minimal baseline RAM;
            # each AI model loads only when the user actually runs a Photo or Document search.
            bridge.ready.emit()

        rec_errors: list[str] = []

        def _rec_photos() -> None:
            if container.pipeline.is_paused:
                return
            try:
                container.reconciler.reconcile_all_roots()
            except Exception as exc:
                logger.exception("Startup photo reconciliation failed")
                rec_errors.append(f"Photos sync: {exc}")

        def _rec_docs() -> None:
            if container.doc_pipeline.is_paused:
                return
            try:
                container.doc_pipeline.reconcile_all_roots()
            except Exception as exc:
                logger.exception("Startup document reconciliation failed")
                rec_errors.append(f"Documents sync: {exc}")

        photo_thread = threading.Thread(
            target=_rec_photos,
            name="sfs-startup-photo-reconcile",
        )
        doc_thread = threading.Thread(
            target=_rec_docs,
            name="sfs-startup-doc-reconcile",
        )
        photo_thread.start()
        doc_thread.start()
        photo_thread.join()
        doc_thread.join()

        if rec_errors:
            bridge.reconcile_failed.emit("Startup sync error — " + "; ".join(rec_errors))
        bridge.reconciled.emit()

    startup_thread = threading.Thread(
        target=_startup_bg,
        name="sfs-window-startup",
        daemon=True,
    )
    startup_thread.start()

    # Idle RAM auto-unload check (defaults to 2 minutes, checked every 30s)
    idle_timer = QTimer()
    idle_timer.setInterval(30_000)
    idle_timer.timeout.connect(idle_mgr.check_and_unload)
    idle_timer.start()

    # Allow clean, immediate Ctrl+C exit when launched from Windows terminal
    sig_timer, interrupted, _sig_handler = install_sigint_quit(app, window, interval_ms=400)

    window.show()
    try:
        code = app.exec()
    finally:
        instance_guard.release()
        sig_timer.stop()
        idle_timer.stop()
        window.find_view.shutdown()
        window.folders_view.shutdown()
        shutdown_indexing_workers(container)
        startup_thread.join()
        QThreadPool.globalInstance().clear()
        QThreadPool.globalInstance().waitForDone()
        try:
            container.close()
        except Exception:
            logger.exception("Error while closing SfsContainer on exit")

    return 130 if interrupted["flag"] else code
