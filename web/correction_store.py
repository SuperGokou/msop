"""
SQLite-backed correction store for RAG feedback loop.

Persists user-approved corrections (raw_text -> FAI fields) and retrieves
similar entries as few-shot examples for the DeepSeek prompt, improving
accuracy over time without retraining.

Matching strategy (3 tiers):
  1. Exact normalized text  -- highest confidence
  2. Numeric signature      -- extract all numbers, sort, match
  3. Nominal value          -- same leading dimension value (fallback)
"""
from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from web.text_utils import normalize_dim_text

# ---------------------------------------------------------------------------
# Numeric extraction helpers
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"[\d]+\.?\d*")


def _extract_numeric_sig(text: str) -> str:
    """Extract all numbers from text, sort, return comma-separated.

    Example: "Phi 45.00 -0.02 -0.05" -> "0.02,0.05,45.0"
    """
    nums = _NUMBER_RE.findall(text)
    if not nums:
        return ""
    floats = sorted(float(n) for n in nums)
    return ",".join(str(v) for v in floats)


def _extract_nominal(text: str) -> str:
    """Extract the leading nominal value from dimension text.

    Looks for the first number (possibly with prefix like Phi, R, M, C).
    Example: "Phi 45.00+0.02/-0.05" -> "45.0"
    """
    m = _NUMBER_RE.search(text)
    if not m:
        return ""
    try:
        return str(float(m.group()))
    except ValueError:
        return ""


# ---------------------------------------------------------------------------
# CorrectionStore
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS corrections (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_text     TEXT NOT NULL,
    normalized   TEXT NOT NULL UNIQUE,
    nominal      TEXT DEFAULT '',
    tol_plus     TEXT DEFAULT '',
    tol_minus    TEXT DEFAULT '',
    cc_sc        TEXT DEFAULT '',
    description  TEXT DEFAULT '',
    machine      TEXT DEFAULT '',
    fixture      TEXT DEFAULT '',
    numeric_sig  TEXT DEFAULT '',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
"""

_CREATE_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_corrections_normalized ON corrections(normalized);",
    "CREATE INDEX IF NOT EXISTS idx_corrections_numeric_sig ON corrections(numeric_sig);",
    "CREATE INDEX IF NOT EXISTS idx_corrections_nominal ON corrections(nominal);",
]


class CorrectionStore:
    """Thread-safe SQLite store for user-approved callout corrections."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._write_lock = threading.Lock()

        # Ensure parent directory exists.
        db_path.parent.mkdir(parents=True, exist_ok=True)

        # Initialize schema.
        conn = self._connect()
        try:
            conn.execute(_CREATE_TABLE_SQL)
            for idx_sql in _CREATE_INDEX_SQL:
                conn.execute(idx_sql)
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        """Create a new connection with WAL mode and row factory."""
        conn = sqlite3.connect(str(self._db_path), timeout=10)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.row_factory = sqlite3.Row
        return conn

    def save_correction(self, raw_text: str, fai: dict) -> None:
        """Save or update a correction for a dimension text.

        Args:
            raw_text: The original dimension text (e.g. "15.75+0.1/-0.05").
            fai: Dict with FAI fields: nominal, tol_plus, tol_minus,
                 cc_sc, description, machine, fixture.
        """
        normalized = normalize_dim_text(raw_text)
        if not normalized:
            return

        numeric_sig = _extract_numeric_sig(normalized)
        nominal = fai.get("nominal", "")
        now = datetime.now(timezone.utc).isoformat()

        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO corrections
                        (raw_text, normalized, nominal, tol_plus, tol_minus,
                         cc_sc, description, machine, fixture,
                         numeric_sig, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(normalized) DO UPDATE SET
                        raw_text    = excluded.raw_text,
                        nominal     = excluded.nominal,
                        tol_plus    = excluded.tol_plus,
                        tol_minus   = excluded.tol_minus,
                        cc_sc       = excluded.cc_sc,
                        description = excluded.description,
                        machine     = excluded.machine,
                        fixture     = excluded.fixture,
                        numeric_sig = excluded.numeric_sig,
                        updated_at  = excluded.updated_at
                    """,
                    (
                        raw_text,
                        normalized,
                        nominal,
                        fai.get("tol_plus", ""),
                        fai.get("tol_minus", ""),
                        fai.get("cc_sc", ""),
                        fai.get("description", ""),
                        fai.get("machine", ""),
                        fai.get("fixture", ""),
                        numeric_sig,
                        now,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def find_similar(self, text: str, limit: int = 5) -> List[dict]:
        """Find similar corrections using tiered matching.

        Tier 1: Exact normalized text match (highest confidence).
        Tier 2: Same numeric signature (all numbers match).
        Tier 3: Same nominal value (fallback).

        Returns up to `limit` corrections, preferring higher tiers.
        """
        normalized = normalize_dim_text(text)
        if not normalized:
            return []

        numeric_sig = _extract_numeric_sig(normalized)
        nominal = _extract_nominal(normalized)

        conn = self._connect()
        try:
            results: list[dict] = []
            seen_ids: set[int] = set()

            # Tier 1: Exact normalized match.
            rows = conn.execute(
                "SELECT * FROM corrections WHERE normalized = ? LIMIT ?",
                (normalized, limit),
            ).fetchall()
            for row in rows:
                if row["id"] not in seen_ids:
                    results.append(dict(row))
                    seen_ids.add(row["id"])

            # Tier 2: Numeric signature match.
            if len(results) < limit and numeric_sig:
                remaining = limit - len(results)
                rows = conn.execute(
                    "SELECT * FROM corrections "
                    "WHERE numeric_sig = ? AND id NOT IN ({}) "
                    "ORDER BY updated_at DESC LIMIT ?".format(
                        ",".join(str(i) for i in seen_ids) if seen_ids else "0"
                    ),
                    (numeric_sig, remaining),
                ).fetchall()
                for row in rows:
                    if row["id"] not in seen_ids:
                        results.append(dict(row))
                        seen_ids.add(row["id"])

            # Tier 3: Nominal value match.
            if len(results) < limit and nominal:
                remaining = limit - len(results)
                rows = conn.execute(
                    "SELECT * FROM corrections "
                    "WHERE nominal = ? AND id NOT IN ({}) "
                    "ORDER BY updated_at DESC LIMIT ?".format(
                        ",".join(str(i) for i in seen_ids) if seen_ids else "0"
                    ),
                    (nominal, remaining),
                ).fetchall()
                for row in rows:
                    if row["id"] not in seen_ids:
                        results.append(dict(row))
                        seen_ids.add(row["id"])

            return results[:limit]

        finally:
            conn.close()

    def count(self) -> int:
        """Return total number of stored corrections."""
        conn = self._connect()
        try:
            row = conn.execute("SELECT COUNT(*) as cnt FROM corrections").fetchone()
            return row["cnt"] if row else 0
        finally:
            conn.close()
