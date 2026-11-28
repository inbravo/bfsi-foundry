"""
Phase 1 — Interactive CLI for the data steward review loop.

Presents each OPEN alignment record for human review.
Steward can: [a]ccept, [m]odify (add note → LLM re-scores), [d]efer, [s]kip.

Confidence delta is shown after re-score: "68 → 87 ↑"

Usage:
    python code/steward.py
    python code/steward.py --model qwen2.5:14b
    python code/steward.py --all   # review DEFERRED records too
"""
# ─────────────────────────────────────────────────────
# Author   : Amit Dixit
# GitHub   : https://github.com/inbravo
# Web      : https://inbravo.github.io
# LinkedIn : https://www.linkedin.com/in/inbravo/
# ─────────────────────────────────────────────────────
from __future__ import annotations

import argparse
import datetime
import getpass
import json
import logging
import sys
from pathlib import Path

import ollama

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "_shared"))
import logging_config  # noqa: E402

from db import get_records, init_db, update_record
from model import HumanStatus

log = logging.getLogger("bfsi.regulatory.steward")

DEFAULT_MODEL = "qwen2.5"
DB_PATH = ROOT / "alignment.db"
MDRM_PATH = ROOT / "data" / "mdrm_rc_e.json"

# ── ANSI colour helpers ───────────────────────────────────────────────────────

_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_CYAN = "\033[36m"
_YELLOW = "\033[33m"
_GREEN = "\033[32m"
_RED = "\033[31m"
_BLUE = "\033[34m"


def _c(text: str, *codes: str) -> str:
    return "".join(codes) + text + _RESET


def _gap_colour(gap_type: str) -> str:
    colours = {
        "DEFINITION": _YELLOW,
        "CALCULATION": _RED,
        "BOUNDARY": _CYAN,
        "COVERAGE": _BLUE,
        "RANGE": _RED,
        "NO_GAP": _GREEN,
    }
    return colours.get(gap_type, "")


def _conf_badge(conf: int) -> str:
    if conf >= 80:
        return _c(f"[{conf}]", _GREEN, _BOLD)
    if conf >= 60:
        return _c(f"[{conf}]", _YELLOW, _BOLD)
    return _c(f"[{conf}]", _RED, _BOLD)


# ── MDRM field context loader ─────────────────────────────────────────────────

def _load_mdrm_index(path: Path) -> dict:
    """Return a minimal name/schedule lookup keyed by MDRM code."""
    raw = json.loads(path.read_text())
    return {item["code"]: item for item in raw}


# ── LLM re-score with steward note ───────────────────────────────────────────

_RESCORE_SYSTEM = """You are a regulatory reporting data specialist reviewing an
MDRM-to-SoR alignment record. A data steward has added a clarifying note.
Re-evaluate the gap assessment and confidence score in light of the note.

Respond ONLY with valid JSON:
{
  "gap_type": "<DEFINITION|CALCULATION|BOUNDARY|COVERAGE|RANGE|NO_GAP>",
  "gap_description": "<updated 2-4 sentence description>",
  "confidence": <integer 0-100>
}"""


def _rescore(record, steward_note: str, model: str) -> dict:
    """
    Re-call Ollama with the original assessment and steward note.

    Args:
        record: AlignmentRecord with existing LLM assessment
        steward_note: human clarification
        model: Ollama model name

    Returns:
        dict with updated gap_type, gap_description, confidence
    """
    user_msg = f"""## Existing LLM Assessment

MDRM Code   : {record.mdrm_code}
SoR Fields  : {record.sor_fields}
Gap Type    : {record.gap_type.value}
Description : {record.gap_description}
Confidence  : {record.llm_confidence}

## Steward Note

{steward_note}

Re-evaluate the gap type and confidence in light of the steward note. Return JSON only."""

    response = ollama.chat(
        model=model,
        messages=[
            {"role": "system", "content": _RESCORE_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        format="json",
    )
    try:
        return json.loads(response.message.content.strip())
    except json.JSONDecodeError:
        return {
            "gap_type": record.gap_type.value,
            "gap_description": record.gap_description,
            "confidence": record.llm_confidence,
        }


# ── display helpers ───────────────────────────────────────────────────────────

def _divider() -> None:
    print(_c("─" * 72, _DIM))


def _print_record(record, idx: int, total: int, mdrm_index: dict) -> None:
    meta = mdrm_index.get(record.mdrm_code, {})
    print()
    _divider()
    print(
        _c(f"  Record {idx}/{total}", _DIM)
        + "  "
        + _c(record.mdrm_code, _BOLD, _CYAN)
        + "  "
        + meta.get("name", "")
    )
    print(f"  Schedule : {meta.get('schedule', '—')}   "
          f"Type : {meta.get('field_type', '—')}")
    print(f"  SoR      : {_c(record.sor_fields, _DIM)}")
    _divider()
    gap_col = _gap_colour(record.gap_type.value)
    print(f"  Gap      : {_c(record.gap_type.value, gap_col, _BOLD)}")
    print(f"  Desc     : {record.gap_description}")
    print(f"  Confidence: {_conf_badge(record.llm_confidence)}")
    _divider()


# ── main review loop ──────────────────────────────────────────────────────────

def main(model: str = DEFAULT_MODEL, include_deferred: bool = False) -> None:
    logging_config.setup()
    init_db(DB_PATH)

    statuses = [HumanStatus.OPEN.value]
    if include_deferred:
        statuses.append(HumanStatus.DEFERRED.value)

    records = []
    for s in statuses:
        records.extend(get_records(DB_PATH, status=s))

    if not records:
        print(_c("  No records to review. Run assess.py first.", _YELLOW))
        return

    mdrm_index = _load_mdrm_index(MDRM_PATH)
    steward = getpass.getuser()
    total = len(records)
    acted = 0

    print(_c(f"\n  MDRM Alignment Steward — {total} records to review", _BOLD))
    print(_c("  Actions: [a]ccept  [m]odify  [d]efer  [s]kip  [q]uit\n", _DIM))

    for idx, record in enumerate(records, 1):
        _print_record(record, idx, total, mdrm_index)

        while True:
            try:
                choice = input("  Action [a/m/d/s/q]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print("\n  Interrupted.")
                break

            if choice == "q":
                print(_c(f"\n  Exited. {acted} records updated.", _YELLOW))
                return

            elif choice == "s":
                print(_c("  Skipped.", _DIM))
                break

            elif choice == "a":
                now = datetime.datetime.utcnow().isoformat()
                update_record(
                    DB_PATH, record.mdrm_code,
                    human_status=HumanStatus.AGREED,
                    final_confidence=record.llm_confidence,
                    agreed_by=steward,
                    agreed_at=now,
                )
                print(_c(f"  Agreed. Confidence locked at {record.llm_confidence}.", _GREEN))
                acted += 1
                break

            elif choice == "m":
                note = input("  Steward note: ").strip()
                if not note:
                    print(_c("  Note cannot be empty. Try again.", _YELLOW))
                    continue
                print(_c("  Re-scoring with Ollama …", _DIM))
                result = _rescore(record, note, model)
                new_conf = max(0, min(100, int(result.get("confidence", record.llm_confidence))))
                delta = new_conf - record.llm_confidence
                arrow = "↑" if delta > 0 else ("↓" if delta < 0 else "→")
                print(
                    f"  New confidence: "
                    + _conf_badge(record.llm_confidence)
                    + f" → {_conf_badge(new_conf)} {arrow}"
                )
                now = datetime.datetime.utcnow().isoformat()
                update_record(
                    DB_PATH, record.mdrm_code,
                    human_status=HumanStatus.MODIFIED,
                    steward_note=note,
                    gap_type=result.get("gap_type", record.gap_type.value),
                    gap_description=result.get("gap_description", record.gap_description),
                    final_confidence=new_conf,
                    agreed_by=steward,
                    agreed_at=now,
                )
                print(_c("  Record updated.", _GREEN))
                acted += 1
                break

            elif choice == "d":
                now = datetime.datetime.utcnow().isoformat()
                update_record(
                    DB_PATH, record.mdrm_code,
                    human_status=HumanStatus.DEFERRED,
                    agreed_by=steward,
                    agreed_at=now,
                )
                print(_c("  Deferred — will appear in next session with --all flag.", _YELLOW))
                acted += 1
                break

            else:
                print(_c("  Enter a, m, d, s or q.", _YELLOW))

    _divider()
    print(_c(f"\n  Review complete — {acted}/{total} records updated.\n", _BOLD))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MDRM alignment steward review CLI")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--all", dest="include_deferred", action="store_true",
                        help="Include DEFERRED records in this session")
    args = parser.parse_args()
    main(model=args.model, include_deferred=args.include_deferred)
