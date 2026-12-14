"""Application configuration for NextGenFileSystem (Visual Semantic Search)."""

from __future__ import annotations

import os
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "NextGenFileSystem"
    return Path.home() / ".nextgen_sfs"


class Settings(BaseSettings):
    """Runtime settings loadable from environment variables (SFS_*) or .env."""

    model_config = SettingsConfigDict(
        env_prefix="SFS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default_factory=_default_data_dir)
    models_dir: Path = Field(default_factory=lambda: _default_data_dir() / "models")

    # Visual embedding model (Apple MobileCLIP-S0 ONNX)
    vision_repo_id: str = "Xenova/mobileclip_s0"
    vision_dim: int = 512
    use_directml: bool = False
    onnx_enable_cpu_mem_arena: bool = False

    # Document text embedding model (BGE-small-en-v1.5 INT8 ONNX — separate from photos)
    doc_repo_id: str = "Qdrant/bge-small-en-v1.5-onnx-Q"
    doc_dim: int = 384
    doc_chunk_words: int = 280
    doc_chunk_overlap: int = 40
    doc_max_pages_per_pdf: int = 60
    doc_max_chunks_per_file: int = 80
    doc_binary_candidate_pool: int = 100
    doc_min_semantic_similarity: float = 0.62
    # OCR pages with only short headers/footers as well as completely scanned pages.
    doc_pdf_ocr_min_chars: int = 80
    doc_ocr_images_enabled: bool = False
    supported_doc_exts: set[str] = Field(
        default_factory=lambda: {".pdf", ".docx", ".pptx", ".txt", ".md", ".csv", ".tsv", ".json", ".log"}
    )
    supported_ocr_image_exts: set[str] = Field(
        default_factory=lambda: {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
    )

    # Indexing batching, near-duplicate skip, & two-stage binary search
    resource_profile: str = "auto"
    onnx_intra_op_threads: int = 2
    indexing_batch_cooldown_ms: int = 15
    ingest_batch_size: int = 32
    low_memory_mode: bool = True
    preload_models_on_startup: bool = False
    idle_unload_seconds: float = 120.0
    near_dup_max_hamming: int = 4
    binary_candidate_pool: int = 150
    vision_min_similarity: float = 0.16
    vision_relative_dropoff: float | None = None

    # Supported image extensions & junk filtering
    supported_image_exts: set[str] = Field(
        default_factory=lambda: {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
    )
    excluded_dir_names: set[str] = Field(
        default_factory=lambda: {
            "$recycle.bin",
            "system volume information",
            "windows",
            "program files",
            "program files (x86)",
            "programdata",
            "appdata",
            ".git",
            "node_modules",
            "site-packages",
            "dist-packages",
            "bower_components",
            "jmods",
            ".next",
            ".nuxt",
            ".pnpm-store",
            ".yarn",
            ".parcel-cache",
            ".turbo",
            ".venv",
            "venv",
            "__pycache__",
            ".cache",
            ".cargo",
            ".gradle",
            ".pytest_cache",
            ".sfs_data",
        }
    )
    min_image_width: int = 64
    min_image_height: int = 64
    min_image_bytes: int = 512

    # Watcher timing
    delete_grace_seconds: float = 1.5
    watcher_debounce_seconds: float = 0.4

    @property
    def db_path(self) -> Path:
        return self.data_dir / "sfs.db"

    @property
    def model_cache_dir(self) -> Path:
        return self.models_dir

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
