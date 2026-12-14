"""Lightweight local ONNX text embedder (BGE-small-en-v1.5 INT8) for Documents & OCR."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from sfs.platform.hf_env import ensure_windowed_stdio_and_hf_env
from sfs.platform.memory import release_unused_memory

_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class TextEmbedder(Protocol):
    @property
    def dim(self) -> int: ...

    @property
    def is_ready(self) -> bool: ...

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, query: str) -> np.ndarray: ...

    def unload(self) -> None: ...


class OnnxBgeTextEmbedder:
    """CPU-friendly INT8 ONNX embedder using Qdrant/bge-small-en-v1.5-onnx-Q (~66 MB, 384-dim)."""

    def __init__(
        self,
        repo_id: str = "Qdrant/bge-small-en-v1.5-onnx-Q",
        dim: int = 384,
        cache_dir: Path | None = None,
        enable_cpu_mem_arena: bool = False,
        max_length: int = 512,
        intra_op_num_threads: int = 2,
    ) -> None:
        self.repo_id = repo_id
        self._dim = dim
        self.cache_dir = cache_dir
        self.enable_cpu_mem_arena = enable_cpu_mem_arena
        self.max_length = max_length
        self.intra_op_num_threads = max(1, int(intra_op_num_threads))
        self._lock = threading.RLock()
        self._query_waiting = 0
        self._session = None
        self._tokenizer = None
        self._input_names: set[str] = set()

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def is_ready(self) -> bool:
        return self._session is not None and self._tokenizer is not None

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        with self._lock:
            if self._session is not None and self._tokenizer is not None:
                return
            ensure_windowed_stdio_and_hf_env()
            from huggingface_hub import hf_hub_download
            import onnxruntime as ort
            from tokenizers import Tokenizer

            cache_str = str(self.cache_dir) if self.cache_dir else None

            def _fetch(fname: str) -> str:
                # Always try local cache first (zero network latency / never hangs on HF Hub)
                try:
                    return hf_hub_download(
                        repo_id=self.repo_id,
                        filename=fname,
                        cache_dir=cache_str,
                        local_files_only=True,
                    )
                except Exception:
                    return hf_hub_download(
                        repo_id=self.repo_id,
                        filename=fname,
                        cache_dir=cache_str,
                    )

            tok_path = _fetch("tokenizer.json")
            # Support both Qdrant's `model_optimized.onnx` and standard `onnx/model_quantized.onnx`
            model_path = None
            for candidate in ("model_optimized.onnx", "onnx/model_quantized.onnx", "model.onnx"):
                try:
                    model_path = _fetch(candidate)
                    break
                except Exception:
                    continue
            if model_path is None:
                raise RuntimeError(f"Could not locate ONNX weights in {self.repo_id}")

            tokenizer = Tokenizer.from_file(tok_path)
            tokenizer.enable_truncation(max_length=self.max_length)
            tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")

            opts = ort.SessionOptions()
            opts.enable_cpu_mem_arena = self.enable_cpu_mem_arena
            if self.intra_op_num_threads > 0:
                opts.intra_op_num_threads = int(self.intra_op_num_threads)
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            # Stop ONNX worker threads from busy-spinning CPU cores while idle between inferences
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            opts.add_session_config_entry("session.inter_op.allow_spinning", "0")

            session = ort.InferenceSession(
                model_path, sess_options=opts, providers=["CPUExecutionProvider"]
            )
            self._input_names = {i.name for i in session.get_inputs()}
            self._tokenizer = tokenizer
            self._session = session

    def _encode_batch(self, texts: Sequence[str], batch_size: int = 8, *, is_query: bool = False) -> np.ndarray:
        if not texts:
            return np.zeros((0, self._dim), dtype=np.float32)

        all_vecs: list[np.ndarray] = []
        for i in range(0, len(texts), batch_size):
            # Yield briefly between mini-batches so user search queries cut straight to the front
            if not is_query and self._query_waiting > 0:
                time.sleep(0.02)
            batch = list(texts[i : i + batch_size])
            with self._lock:
                self._ensure_loaded()
                assert self._tokenizer is not None and self._session is not None
                encoded = self._tokenizer.encode_batch(batch)
                input_ids = np.array([e.ids for e in encoded], dtype=np.int64)
                attention_mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)

                feeds: dict[str, np.ndarray] = {
                    "input_ids": input_ids,
                    "attention_mask": attention_mask,
                }
                if "token_type_ids" in self._input_names:
                    feeds["token_type_ids"] = np.array([e.type_ids for e in encoded], dtype=np.int64)

                outputs = self._session.run(None, feeds)
                hidden = np.asarray(outputs[0], dtype=np.float32)
                # BGE uses CLS token pooling (index 0) when output is 3D [batch, seq, dim]
                pooled = hidden[:, 0, :] if hidden.ndim == 3 else hidden
                norms = np.linalg.norm(pooled, axis=1, keepdims=True)
                pooled = pooled / np.clip(norms, 1e-12, None)
                all_vecs.append(pooled)

        return np.vstack(all_vecs).astype(np.float32)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode_batch(texts, batch_size=8, is_query=False)

    def embed_query(self, query: str) -> np.ndarray:
        prefixed = f"{_BGE_QUERY_PREFIX}{query.strip()}"
        self._query_waiting += 1
        try:
            return self._encode_batch([prefixed], batch_size=1, is_query=True)[0]
        finally:
            self._query_waiting = max(0, self._query_waiting - 1)

    def unload(self) -> None:
        with self._lock:
            self._session = None
            self._tokenizer = None
            self._input_names = set()
        release_unused_memory()
