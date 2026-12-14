"""Lazy-loaded Apple MobileCLIP-S0 ONNX visual-text embedder."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image

from sfs.platform.hf_env import ensure_windowed_stdio_and_hf_env
from sfs.platform.memory import release_unused_memory

logger = logging.getLogger(__name__)


def _l2_normalize_rows(arr: np.ndarray) -> list[np.ndarray]:
    mat = np.asarray(arr, dtype=np.float32)
    if mat.ndim == 1:
        mat = mat.reshape(1, -1)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms > 1e-12, norms, 1.0)
    mat = mat / norms
    return [mat[i] for i in range(mat.shape[0])]


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        arr = arr / norm
    return arr


def _preprocess_mobileclip_image(image: Image.Image, target_size: int = 256) -> np.ndarray:
    """Exact Apple MobileCLIP-S0 preprocessing: shortest edge -> 256, center crop 256x256, /255."""
    rgb = image.convert("RGB") if image.mode != "RGB" else image
    w, h = rgb.size
    if w < h:
        new_w = target_size
        new_h = max(target_size, int(round(h * (target_size / w))))
    else:
        new_h = target_size
        new_w = max(target_size, int(round(w * (target_size / h))))
    if (w, h) != (new_w, new_h):
        rgb = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)

    left = (new_w - target_size) // 2
    top = (new_h - target_size) // 2
    cropped = rgb.crop((left, top, left + target_size, top + target_size))

    arr = np.asarray(cropped, dtype=np.float32) * (1.0 / 255.0)
    return np.transpose(arr, (2, 0, 1))


def _create_ort_session(
    onnx_path: str,
    *,
    use_directml: bool,
    enable_cpu_mem_arena: bool,
    intra_op_num_threads: int = 2,
):
    import onnxruntime as ort

    sess_opts = ort.SessionOptions()
    sess_opts.log_severity_level = 3
    sess_opts.enable_cpu_mem_arena = enable_cpu_mem_arena
    if intra_op_num_threads > 0:
        sess_opts.intra_op_num_threads = int(intra_op_num_threads)
    sess_opts.inter_op_num_threads = 1
    # Stop ONNX worker threads from busy-spinning CPU cores while idle between inferences
    sess_opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    sess_opts.add_session_config_entry("session.inter_op.allow_spinning", "0")

    available = ort.get_available_providers()
    if use_directml and "DmlExecutionProvider" in available:
        sess_opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sess_opts.enable_mem_pattern = False
        try:
            return ort.InferenceSession(
                onnx_path,
                sess_options=sess_opts,
                providers=["DmlExecutionProvider", "CPUExecutionProvider"],
            )
        except Exception as exc:
            logger.warning("DirectML session failed (%s), falling back to CPUExecutionProvider", exc)

    return ort.InferenceSession(
        onnx_path,
        sess_options=sess_opts,
        providers=["CPUExecutionProvider"],
    )


class MobileClipVisionEmbedder:
    """Apple MobileCLIP-S0 ONNX embedder (~105 MB, 512-dim visual-text space)."""

    IMAGE_SIZE = 256
    CONTEXT_LENGTH = 77

    def __init__(
        self,
        repo_id: str = "Xenova/mobileclip_s0",
        vision_file: str = "onnx/vision_model.onnx",
        text_file: str = "onnx/text_model_int8.onnx",
        dim: int = 512,
        cache_dir: Path | str | None = None,
        use_directml: bool = False,
        enable_cpu_mem_arena: bool = False,
        intra_op_num_threads: int = 2,
    ) -> None:
        self._repo_id = repo_id
        self._vision_file = vision_file
        self._text_file = text_file
        self._dim = dim
        self._cache_dir = str(cache_dir) if cache_dir else None
        self._use_directml = use_directml
        self._enable_cpu_mem_arena = enable_cpu_mem_arena
        self._intra_op_num_threads = max(1, int(intra_op_num_threads))

        self._vis_session = None
        self._txt_session = None
        self._tokenizer = None
        # Separate locks so photo search (_txt_lock) never waits on photo indexing (_vis_lock)
        self._vis_lock = threading.RLock()
        self._txt_lock = threading.RLock()

    @property
    def model_id(self) -> str:
        return self._repo_id

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def is_search_ready(self) -> bool:
        return self._txt_session is not None and self._tokenizer is not None

    def preload_search_model(self) -> None:
        self._ensure_text_session_and_tokenizer()

    def _download(self, filename: str) -> str:
        ensure_windowed_stdio_and_hf_env()
        from huggingface_hub import hf_hub_download

        # Try local cache first (zero network latency / never hangs on HF Hub)
        try:
            return hf_hub_download(
                repo_id=self._repo_id,
                filename=filename,
                cache_dir=self._cache_dir,
                local_files_only=True,
            )
        except Exception:
            return hf_hub_download(
                repo_id=self._repo_id,
                filename=filename,
                cache_dir=self._cache_dir,
            )

    def _ensure_vision_session(self):
        if self._vis_session is None:
            with self._vis_lock:
                if self._vis_session is None:
                    model_path = self._download(self._vision_file)
                    self._vis_session = _create_ort_session(
                        model_path,
                        use_directml=self._use_directml,
                        enable_cpu_mem_arena=self._enable_cpu_mem_arena,
                        intra_op_num_threads=self._intra_op_num_threads,
                    )
        return self._vis_session

    def _ensure_text_session_and_tokenizer(self):
        if self._txt_session is None or self._tokenizer is None:
            with self._txt_lock:
                if self._tokenizer is None:
                    from tokenizers import Tokenizer

                    tok_path = self._download("tokenizer.json")
                    tok = Tokenizer.from_file(tok_path)
                    tok.enable_truncation(max_length=self.CONTEXT_LENGTH)
                    tok.enable_padding(length=self.CONTEXT_LENGTH, pad_id=0)
                    self._tokenizer = tok
                if self._txt_session is None:
                    model_path = self._download(self._text_file)
                    self._txt_session = _create_ort_session(
                        model_path,
                        use_directml=False,
                        enable_cpu_mem_arena=self._enable_cpu_mem_arena,
                        intra_op_num_threads=self._intra_op_num_threads,
                    )
        return self._txt_session, self._tokenizer

    def embed_images(self, images: Sequence[Image.Image]) -> list[np.ndarray]:
        if not images:
            return []
        batch = np.stack(
            [_preprocess_mobileclip_image(im, self.IMAGE_SIZE) for im in images], axis=0
        )
        with self._vis_lock:
            session = self._ensure_vision_session()
            in_name = session.get_inputs()[0].name
            out_names = [o.name for o in session.get_outputs()]
            target_out = "image_embeds" if "image_embeds" in out_names else out_names[0]
            outputs = session.run([target_out], {in_name: batch})[0]
        return _l2_normalize_rows(outputs)

    def embed_query_text(self, query: str) -> np.ndarray:
        with self._txt_lock:
            session, tokenizer = self._ensure_text_session_and_tokenizer()
            enc = tokenizer.encode(query)
            input_ids = np.asarray([enc.ids], dtype=np.int64)
            feed: dict[str, np.ndarray] = {}
            for inp in session.get_inputs():
                if "attention" in inp.name:
                    feed[inp.name] = np.asarray([enc.attention_mask], dtype=np.int64)
                else:
                    feed[inp.name] = input_ids
            out_names = [o.name for o in session.get_outputs()]
            target_out = "text_embeds" if "text_embeds" in out_names else out_names[0]
            out = session.run([target_out], feed)[0]
        return _l2_normalize(out[0])

    def unload_image_encoder(self) -> None:
        with self._vis_lock:
            self._vis_session = None
        release_unused_memory()

    def unload_all(self) -> None:
        """Unload both image and text ONNX sessions to minimize idle RAM."""
        with self._vis_lock:
            self._vis_session = None
        with self._txt_lock:
            self._txt_session = None
        release_unused_memory()
