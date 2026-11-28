"""
SQLite persistence layer for MDRM alignment records.

Schema: one row per MDRM field.  Upsert semantics — re-running assess.py
refreshes LLM scores without losing steward decisions already in the DB.
"""
# ─────────────────────────────────────────────────────
# Author   : Amit Dixit
# GitHub   : https://github.com/inbravo
# Web      : https://inbravo.github.io
# LinkedIn : https://www.linkedin.com/in/inbravo/
# ─────────────────────────────────────────────────────
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Optional

from model import AlignmentRecord, GapType, HumanStatus

log = logging.getLogger("bfsi.regulatory.db")

# ── DDL ───────────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS alignment_records (
    mdrm_code        TEXT PRIMARY KEY,
    sor_fields       TEXT NOT NULL,
    gap_type         TEXT NOT NULL,
    gap_description  TEXT NOT NULL,
    llm_confidence   INTEGER NOT NULL,
    human_status     TEXT NOT NULL DEFAULT 'OPEN',
    steward_note     TEXT,
    final_confidence INTEGER,
    agreed_by        TEXT,
    agreed_at        TEXT
);
"""


# ── public API ────────────────────────────────────────────────────────────────

def init_db(db_path: Path) -> None:
    """
    Create the alignment_records table if it does not already exist.

    Args:
        db_path: path to the SQLite file (created if absent)
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as con:
        con.execute(_DDL)
    log.info("DB initialised at %s", db_path)


def upsert_record(db_path: Path, record: AlignmentRecord) -> None:
    """
    Insert or replace one alignment record.

    If a record for the same mdrm_code already exists and the human_status
    is not OPEN, the steward fields are preserved — only LLM fields are updated.

    Args:
        db_path: path to the SQLite file
        record: AlignmentRecord to persist
    """
    with sqlite3.connect(db_path) as con:
        existing = con.execute(
            "SELECT human_status, steward_note, final_confidence, agreed_by, agreed_at "
            "FROM alignment_records WHERE mdrm_code = ?",
            (record.mdrm_code,),
        ).fetchone()

        if existing and existing[0] != HumanStatus.OPEN.value:
            # preserve human decision — update only LLM-sourced columns
            con.execute(
                "UPDATE alignment_records SET sor_fields=?, gap_type=?, gap_description=?, "
                "llm_confidence=? WHERE mdrm_code=?",
                (record.sor_fields, record.gap_type.value, record.gap_description,
                 record.llm_confidence, record.mdrm_code),
            )
            log.debug("LLM fields refreshed for %s (steward decision preserved)", record.mdrm_code)
        else:
            con.execute(
                "INSERT OR REPLACE INTO alignment_records VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    record.mdrm_code,
                    record.sor_fields,
                    record.gap_type.value,
                    record.gap_description,
                    record.llm_confidence,
                    record.human_status.value,
                    record.steward_note,
                    record.final_confidence,
                    record.agreed_by,
                    record.agreed_at,
                ),
            )
            log.debug("Upserted record for %s", record.mdrm_code)


def get_records(db_path: Path, status: Optional[str] = None) -> list[AlignmentRecord]:
    """
    Return alignment records, optionally filtered by human_status.

    Args:
        db_path: path to the SQLite file
        status: HumanStatus value to filter on, or None for all records

    Returns:
        List of AlignmentRecord objects
    """
    with sqlite3.connect(db_path) as con:
        con.row_factory = sqlite3.Row
        if status:
            rows = con.execute(
                "SELECT * FROM alignment_records WHERE human_status = ? ORDER BY mdrm_code",
                (status,),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM alignment_records ORDER BY mdrm_code"
            ).fetchall()

    return [_row_to_record(r) for r in rows]


def update_record(db_path: Path, mdrm_code: str, **kwargs) -> None:
    """
    Update specific fields on an existing record.

    Args:
        db_path: path to the SQLite file
        mdrm_code: primary key of the record to update
        **kwargs: column=value pairs to set
    """
    if not kwargs:
        return
    # coerce enum values to their string representations
    safe = {k: (v.value if hasattr(v, "value") else v) for k, v in kwargs.items()}
    set_clause = ", ".join(f"{col} = ?" for col in safe)
    values = list(safe.values()) + [mdrm_code]
    with sqlite3.connect(db_path) as con:
        con.execute(
            f"UPDATE alignment_records SET {set_clause} WHERE mdrm_code = ?",
            values,
        )
    log.debug("Updated %s: %s", mdrm_code, list(safe.keys()))


# ── helpers ───────────────────────────────────────────────────────────────────

def _row_to_record(row: sqlite3.Row) -> AlignmentRecord:
    return AlignmentRecord(
        mdrm_code=row["mdrm_code"],
        sor_fields=row["sor_fields"],
        gap_type=GapType(row["gap_type"]),
        gap_description=row["gap_description"],
        llm_confidence=row["llm_confidence"],
        human_status=HumanStatus(row["human_status"]),
        steward_note=row["steward_note"],
        final_confidence=row["final_confidence"],
        agreed_by=row["agreed_by"],
        agreed_at=row["agreed_at"],
    )
