"""SQLite persistence for palette-picker schemes and generation runs.

Only stdlib sqlite3. One confirmation = one scheme + one run in a single
transaction, so an interrupted process can never leave half a record.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS schemes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  palette_id TEXT NOT NULL,
  mode TEXT NOT NULL,
  tweaks_json TEXT,
  brand_hex TEXT,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scheme_id INTEGER NOT NULL REFERENCES schemes(id),
  out_dir TEXT,
  contrast_json TEXT,
  override INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schemes_created ON schemes(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_scheme ON runs(scheme_id);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # The handler may run on a server thread; serialise all access.
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.lock = threading.RLock()
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def save(self, *, name: str, palette_id: str, mode: str,
             tweaks: dict | None, brand_hex: str | None,
             payload: dict, out_dir: str, contrast: dict,
             override: bool = False) -> int:
        """Persist a confirmed scheme + its generation run atomically."""
        created = now()
        with self.lock:
            return self._save_locked(
                name=name, palette_id=palette_id, mode=mode, tweaks=tweaks,
                brand_hex=brand_hex, payload=payload, out_dir=out_dir,
                contrast=contrast, override=override, created=created)

    def _save_locked(self, *, name, palette_id, mode, tweaks, brand_hex,
                     payload, out_dir, contrast, override, created) -> int:
        cur = self.conn.cursor()
        try:
            cur.execute("BEGIN")
            cur.execute(
                "INSERT INTO schemes (name, palette_id, mode, tweaks_json, brand_hex, "
                "payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, palette_id, mode,
                 json.dumps(tweaks or {}, ensure_ascii=False),
                 brand_hex, json.dumps(payload, ensure_ascii=False), created),
            )
            scheme_id = cur.lastrowid
            cur.execute(
                "INSERT INTO runs (scheme_id, out_dir, contrast_json, override, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (scheme_id, out_dir, json.dumps(contrast, ensure_ascii=False),
                 int(bool(override)), created),
            )
            self.conn.commit()
            return int(scheme_id)
        except Exception:
            self.conn.rollback()
            raise

    def list_schemes(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, name, palette_id, mode, brand_hex, created_at "
                "FROM schemes ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_scheme(self, scheme_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM schemes WHERE id = ?", (scheme_id,)
            ).fetchone()
            if not row:
                return None
            result = dict(row)
            result["tweaks"] = json.loads(result.pop("tweaks_json") or "{}")
            result["payload"] = json.loads(result.pop("payload_json"))
            return result

    def runs_for(self, scheme_id: int) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM runs WHERE scheme_id = ? ORDER BY id DESC", (scheme_id,)
            ).fetchall()]
