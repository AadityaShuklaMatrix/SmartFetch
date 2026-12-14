"""Tests for live watchdog filesystem monitoring and offline reconciliation with zero re-embedding."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from sfs.container import SfsContainer
from sfs.core.types import SearchQuery


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.08) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def test_live_watcher_move_rename_folder_rename_and_delete_zero_reembed(
    test_container: SfsContainer, sample_images_dir: dict[str, Path], tmp_path: Path
) -> None:
    watch_dir = tmp_path / "watched_workspace"
    watch_dir.mkdir(parents=True, exist_ok=True)
    norm = test_container.platform.normalize_path

    initial_file = watch_dir / "suit_initial.png"
    shutil.copy2(sample_images_dir["suit"], initial_file)
    test_container.pipeline.index_directory(watch_dir)

    vis = test_container.vision_embedder
    assert vis.image_embed_calls == 1
    orig_id = test_container.file_repo.get_by_path(norm(initial_file)).id

    test_container.start_background_services(reconcile_on_start=False)

    # 1. Rename file -> path updates, zero re-embed
    renamed_file = watch_dir / "my_suit.png"
    initial_file.rename(renamed_file)
    assert _wait_until(lambda: test_container.file_repo.get_by_path(norm(renamed_file)) is not None)
    assert test_container.file_repo.get_by_path(norm(renamed_file)).id == orig_id
    assert vis.image_embed_calls == 1

    # 2. Move into subfolder -> path updates, zero re-embed
    subdir = watch_dir / "Formal"
    subdir.mkdir()
    moved_file = subdir / "my_suit.png"
    renamed_file.rename(moved_file)
    assert _wait_until(lambda: test_container.file_repo.get_by_path(norm(moved_file)) is not None)
    assert vis.image_embed_calls == 1

    # 3. Rename parent subfolder -> descendant path updates, zero re-embed
    renamed_subdir = watch_dir / "Portraits"
    subdir.rename(renamed_subdir)
    expected_nested = renamed_subdir / "my_suit.png"
    assert _wait_until(lambda: test_container.file_repo.get_by_path(norm(expected_nested)) is not None)
    assert vis.image_embed_calls == 1

    hits = test_container.search_engine.search(SearchQuery(query="guy in a suit"))
    assert len(hits) == 1 and hits[0].path == norm(expected_nested)

    # 4. Delete -> removed cleanly
    expected_nested.unlink()
    assert _wait_until(lambda: test_container.file_repo.get_by_id(orig_id) is None)


def test_offline_reconciler_detects_moves_without_reembed(
    test_container: SfsContainer, sample_images_dir: dict[str, Path], tmp_path: Path
) -> None:
    ws = tmp_path / "offline_ws"
    ws.mkdir()
    f1 = ws / "sunset_raw.png"
    shutil.copy2(sample_images_dir["sunset"], f1)
    test_container.pipeline.index_directory(ws)

    vis_before = test_container.vision_embedder.image_embed_calls
    orig_id = test_container.file_repo.get_by_path(test_container.platform.normalize_path(f1)).id

    archive = ws / "Trips"
    archive.mkdir()
    f1_moved = archive / "beach_sunset.png"
    f1.rename(f1_moved)

    summary = test_container.reconciler.reconcile_all_roots()
    assert summary["moved"] == 1
    assert summary["indexed"] == 0
    assert test_container.vision_embedder.image_embed_calls == vis_before
    assert test_container.file_repo.get_by_id(orig_id).path == test_container.platform.normalize_path(f1_moved)


def test_reconcile_shutdown_or_oserror_does_not_delete_offline_renamed_photos(
    test_container, sample_images_dir, monkeypatch
) -> None:
    """Regression: shutdown or OSError during photo reconcile must NEVER prune offline-renamed records."""
    root = sample_images_dir["root"]
    test_container.pipeline.index_directory(root)
    f1 = sample_images_dir["sunset"]
    orig_rec = test_container.file_repo.get_by_path(test_container.platform.normalize_path(f1))
    assert orig_rec is not None
    orig_id = orig_rec.id

    # Rename offline
    renamed = root / "sunset_renamed.jpg"
    f1.rename(renamed)

    # 1. Shutdown requested before matching -> must return early without deleting orig_id
    test_container.pipeline.request_shutdown()
    test_container.reconciler.reconcile_root(root)
    assert test_container.file_repo.get_by_id(orig_id) is not None
    test_container.pipeline._shutdown_event.clear()

    # 2. OSError during get_file_identity -> incomplete scan must defer pruning orig_id
    orig_get_id = test_container.platform.get_file_identity

    def _raise_oserror(_path):
        raise OSError("simulated >260 char path error")

    monkeypatch.setattr(test_container.platform, "get_file_identity", _raise_oserror)
    test_container.reconciler.reconcile_root(root)
    assert test_container.file_repo.get_by_id(orig_id) is not None

    # 3. Clean retry matches the moved file cleanly
    monkeypatch.setattr(test_container.platform, "get_file_identity", orig_get_id)
    summary = test_container.reconciler.reconcile_root(root)
    assert summary["moved"] == 1
    assert test_container.file_repo.get_by_id(orig_id) is not None
