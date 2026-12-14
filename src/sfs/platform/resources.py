"""Adaptive hardware-aware indexing resource profiles (4 GB RAM / low-power CPU friendly)."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from sfs.config import Settings

logger = logging.getLogger(__name__)

ResourceProfileName = Literal["light", "balanced", "performance"]


@dataclass(frozen=True)
class ResourceProfile:
    """Indexing tuning parameters matched to the PC's available RAM and CPU cores."""

    name: ResourceProfileName
    total_ram_gb: float
    cpu_cores: int
    ingest_batch_size: int
    idle_unload_seconds: float
    doc_max_pages_per_pdf: int
    doc_max_chunks_per_file: int
    onnx_intra_op_threads: int = 2
    indexing_batch_cooldown_ms: int = 15
    low_memory_mode: bool = True
    onnx_enable_cpu_mem_arena: bool = False


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def detect_total_ram_gb() -> float:
    """Return total physical RAM in GB using Win32 GlobalMemoryStatusEx (safe fallback: 8.0 GB)."""
    if sys.platform == "win32":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
            kernel32.GlobalMemoryStatusEx.restype = ctypes.c_int
            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return round(status.ullTotalPhys / (1024.0 ** 3), 2)
        except Exception:
            logger.debug("GlobalMemoryStatusEx failed; using default 8.0 GB", exc_info=True)
    return 8.0


def detect_cpu_cores() -> int:
    """Return logical CPU core count (minimum 1)."""
    return max(1, int(os.cpu_count() or 2))


def choose_resource_profile(
    total_ram_gb: float | None = None,
    cpu_cores: int | None = None,
) -> ResourceProfile:
    """Select an indexing profile so background indexing never starves the OS or UI."""
    ram = detect_total_ram_gb() if total_ram_gb is None else float(total_ram_gb)
    cores = detect_cpu_cores() if cpu_cores is None else max(1, int(cpu_cores))

    if ram <= 6.0 or cores <= 2:
        return profile_by_name("light", total_ram_gb=ram, cpu_cores=cores)
    # Default Auto to 'balanced' even on 16 GB+ laptops so background indexing stays ~25% CPU
    return profile_by_name("balanced", total_ram_gb=ram, cpu_cores=cores)


def profile_by_name(
    name: str,
    *,
    total_ram_gb: float | None = None,
    cpu_cores: int | None = None,
) -> ResourceProfile:
    """Return a specific named ResourceProfile ('light', 'balanced', 'performance') or auto-detect."""
    ram = detect_total_ram_gb() if total_ram_gb is None else float(total_ram_gb)
    cores = detect_cpu_cores() if cpu_cores is None else max(1, int(cpu_cores))
    key = (name or "auto").strip().lower()
    if key == "light":
        return ResourceProfile(
            name="light",
            total_ram_gb=ram,
            cpu_cores=cores,
            ingest_batch_size=8,
            idle_unload_seconds=30.0,
            doc_max_pages_per_pdf=30,
            doc_max_chunks_per_file=40,
            onnx_intra_op_threads=1,
            indexing_batch_cooldown_ms=50,
        )
    if key == "balanced":
        return ResourceProfile(
            name="balanced",
            total_ram_gb=ram,
            cpu_cores=cores,
            ingest_batch_size=16,
            idle_unload_seconds=60.0,
            doc_max_pages_per_pdf=50,
            doc_max_chunks_per_file=60,
            onnx_intra_op_threads=max(1, min(2, cores // 4)),
            indexing_batch_cooldown_ms=15,
        )
    if key == "performance":
        return ResourceProfile(
            name="performance",
            total_ram_gb=ram,
            cpu_cores=cores,
            ingest_batch_size=32,
            idle_unload_seconds=120.0,
            doc_max_pages_per_pdf=60,
            doc_max_chunks_per_file=80,
            onnx_intra_op_threads=max(2, min(4, cores // 3)),
            indexing_batch_cooldown_ms=0,
        )
    return choose_resource_profile(total_ram_gb=ram, cpu_cores=cores)


def apply_resource_profile(
    settings: Settings,
    profile: ResourceProfile | None = None,
    *,
    force: bool = False,
) -> ResourceProfile:
    """Apply the selected resource profile to settings (respecting explicit user overrides unless force=True)."""
    pref = getattr(settings, "resource_profile", "auto")
    chosen = profile or profile_by_name(pref)
    if force or pref == "auto" or pref in ("light", "balanced", "performance"):
        if force or "ingest_batch_size" not in settings.model_fields_set:
            settings.ingest_batch_size = chosen.ingest_batch_size
        if force or "idle_unload_seconds" not in settings.model_fields_set:
            settings.idle_unload_seconds = chosen.idle_unload_seconds
        if force or "doc_max_pages_per_pdf" not in settings.model_fields_set:
            settings.doc_max_pages_per_pdf = chosen.doc_max_pages_per_pdf
        if force or "doc_max_chunks_per_file" not in settings.model_fields_set:
            settings.doc_max_chunks_per_file = chosen.doc_max_chunks_per_file
        if force or "onnx_intra_op_threads" not in settings.model_fields_set:
            settings.onnx_intra_op_threads = chosen.onnx_intra_op_threads
        if force or "indexing_batch_cooldown_ms" not in settings.model_fields_set:
            settings.indexing_batch_cooldown_ms = chosen.indexing_batch_cooldown_ms
        if force or "low_memory_mode" not in settings.model_fields_set:
            settings.low_memory_mode = chosen.low_memory_mode
        if force or "onnx_enable_cpu_mem_arena" not in settings.model_fields_set:
            settings.onnx_enable_cpu_mem_arena = chosen.onnx_enable_cpu_mem_arena
    logger.info(
        "Resource profile '%s' active (RAM=%.1f GB, cores=%d, batch=%d, max_chunks=%d, idle_unload=%.0fs)",
        chosen.name,
        chosen.total_ram_gb,
        chosen.cpu_cores,
        settings.ingest_batch_size,
        settings.doc_max_chunks_per_file,
        settings.idle_unload_seconds,
    )
    return chosen
