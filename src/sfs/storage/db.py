"""Thread-safe SQLite connection manager with WAL and 1-bit binary sqlite-vec."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Iterator

import sqlite_vec

SCHEMA_VERSION = "4_binary_f16"


class Database:
    """Manages SQLite connections, sqlite-vec bit[] table, and write serialization."""

    def __init__(
        self,
        db_path: Path | str,
        vision_dim: int = 512,
        vision_model_id: str | None = None,
        doc_dim: int = 384,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.vision_dim = int(vision_dim)
        if self.vision_dim % 8 != 0:
            raise ValueError(f"vision_dim must be a multiple of 8 for bit[] storage, got {self.vision_dim}")
        self.doc_dim = int(doc_dim)
        if self.doc_dim % 8 != 0:
            raise ValueError(f"doc_dim must be a multiple of 8 for bit[] storage, got {self.doc_dim}")
        self.vision_model_id = vision_model_id
        self._write_lock = threading.RLock()
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._conn_lock = threading.Lock()
        self._initialize_schema()

    def _create_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        with self._conn_lock:
            self._connections.append(conn)
        return conn

    def get_conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._create_connection()
            self._local.conn = conn
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self.get_conn()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                yield conn
                conn.commit()
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise

    def _needs_schema_reset(self, conn: sqlite3.Connection) -> bool:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "files" not in tables:
            return False
        if "system_meta" not in tables:
            return True
        row = conn.execute(
            "SELECT value FROM system_meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None or row["value"] != SCHEMA_VERSION:
            return True
        if self.vision_model_id:
            mrow = conn.execute(
                "SELECT value FROM system_meta WHERE key = 'vision_model_id'"
            ).fetchone()
            if mrow is None or mrow["value"] != self.vision_model_id:
                return True
        return False

    def _backup_and_reset_legacy_db(self) -> None:
        self.close()
        backup_path = self.db_path.with_suffix(".db.bak")
        if self.db_path.exists():
            if backup_path.exists():
                backup_path.unlink()
            self.db_path.rename(backup_path)
        for sidecar_ext in ("-wal", "-shm"):
            sidecar = Path(str(self.db_path) + sidecar_ext)
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass

    def _initialize_schema(self) -> None:
        schema_sql = (
            resources.files("sfs.storage").joinpath("schema.sql").read_text(encoding="utf-8")
        )
        with self._write_lock:
            conn = self.get_conn()
            if self._needs_schema_reset(conn):
                self._backup_and_reset_legacy_db()
                conn = self.get_conn()

            conn.executescript(schema_sql)
            # 1-bit binary vector table for images: 64 bytes/image for 512-dim
            conn.execute(
                f"""
                CREATE VIRTUAL TABLE IF NOT EXISTS vec_image_bin USING vec0(
                    content_id  INTEGER PRIMARY KEY,
                    embedding   bit[{self.vision_dim}]
                );
                """
            )
            # 1-bit binary vector table for document chunks: 48 bytes/chunk for 384-dim
            conn.execute(
                f"""
                CREATE VIRTUAL TABLE IF NOT EXISTS vec_doc_bin USING vec0(
                    chunk_id    INTEGER PRIMARY KEY,
                    embedding   bit[{self.doc_dim}]
                );
                """
            )
            self._verify_or_store_meta(conn, "schema_version", SCHEMA_VERSION)
            self._verify_or_store_meta(conn, "vision_dim", str(self.vision_dim))
            if self.vision_model_id:
                self._verify_or_store_meta(conn, "vision_model_id", self.vision_model_id)
            conn.commit()

    def get_meta(self, key: str) -> str | None:
        row = self.get_conn().execute(
            "SELECT value FROM system_meta WHERE key = ?", (key,)
        ).fetchone()
        return str(row["value"]) if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO system_meta(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    @staticmethod
    def _verify_or_store_meta(conn: sqlite3.Connection, key: str, expected: str) -> None:
        row = conn.execute("SELECT value FROM system_meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO system_meta(key, value) VALUES (?, ?)", (key, expected))
        elif row["value"] != expected:
            raise ValueError(
                f"Database {key} mismatch: existing DB uses {row['value']}, configured {expected}."
            )

    def close(self) -> None:
        with self._conn_lock:
            for conn in self._connections:
                try:
                    conn.close()
                except Exception:
                    pass
            self._connections.clear()
        self._local = threading.local()
