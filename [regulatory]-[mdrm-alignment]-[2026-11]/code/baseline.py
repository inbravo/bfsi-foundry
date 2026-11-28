"""
Baseline Data Model (BDM) generation.

Reads all AGREED and MODIFIED alignment records from alignment.db
and produces data/baseline.json — the formal governance artifact
mapping each MDRM field to its SoR source(s), transform rule,
boundary notes, steward, and confidence score.

Usage:
    python code/baseline.py
"""
# ─────────────────────────────────────────────────────
# Author   : Amit Dixit
# GitHub   : https://github.com/inbravo
# Web      : https://inbravo.github.io
# LinkedIn : https://www.linkedin.com/in/inbravo/
# ─────────────────────────────────────────────────────
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "_shared"))
import logging_config  # noqa: E402

from db import get_records

DB_PATH = ROOT / "alignment.db"
from model import HumanStatus

log = logging.getLogger("bfsi.regulatory.baseline")

MDRM_PATH = ROOT / "data" / "mdrm_rc_e.json"
SOR_PATH = ROOT / "data" / "sor_core_banking.json"
BASELINE_PATH = ROOT / "data" / "baseline.json"


# ── transform rule derivation ─────────────────────────────────────────────────

_GAP_TRANSFORM: dict[str, str] = {
    "NO_GAP": "Direct lift — no transformation required",
    "CALCULATION": "Computed field — apply formula specified in MDRM calculation attribute",
    "BOUNDARY": "Filter transformation — apply inclusion/exclusion conditions per MDRM boundary",
    "RANGE": "Unit conversion required — MDRM expects Thousands USD; SoR stores Full USD (÷ 1000)",
    "COVERAGE": "Coverage gap — SoR population is incomplete; manual review or supplemental source required",
    "DEFINITION": "Definition gap — verify semantic alignment with business line before mapping",
}


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    logging_config.setup()

    # load MDRM metadata for enrichment
    mdrm_index = {item["code"]: item for item in json.loads(MDRM_PATH.read_text())}
    sor_index = {item["field_name"]: item for item in json.loads(SOR_PATH.read_text())}

    # pull agreed / modified records
    agreed = get_records(DB_PATH, status=HumanStatus.AGREED.value)
    modified = get_records(DB_PATH, status=HumanStatus.MODIFIED.value)
    records = agreed + modified
    log.info("Building BDM from %d agreed + %d modified records", len(agreed), len(modified))

    bdm_entries = []
    for rec in sorted(records, key=lambda r: r.mdrm_code):
        mdrm_meta = mdrm_index.get(rec.mdrm_code, {})
        sor_field_names = [f.strip() for f in rec.sor_fields.split(",")]

        # build SoR source details
        sor_sources = []
        for fname in sor_field_names:
            sf = sor_index.get(fname, {})
            sor_sources.append({
                "system": sf.get("system", "Unknown"),
                "field_name": fname,
                "data_type": sf.get("data_type", ""),
                "unit": sf.get("unit", ""),
                "nullable": sf.get("nullable", None),
            })

        transform = _GAP_TRANSFORM.get(rec.gap_type.value, "Review required")
        # append boundary note if gap involves inclusion/exclusion
        boundary_note = mdrm_meta.get("boundary", "")

        entry = {
            "mdrm_code": rec.mdrm_code,
            "mdrm_name": mdrm_meta.get("name", ""),
            "schedule": mdrm_meta.get("schedule", ""),
            "field_type": mdrm_meta.get("field_type", ""),
            "gap_type": rec.gap_type.value,
            "gap_description": rec.gap_description,
            "transform_rule": transform,
            "boundary_note": boundary_note,
            "sor_sources": sor_sources,
            "steward_note": rec.steward_note,
            "agreed_by": rec.agreed_by,
            "agreed_at": rec.agreed_at,
            "confidence": rec.final_confidence if rec.final_confidence is not None else rec.llm_confidence,
            "status": rec.human_status.value,
        }
        bdm_entries.append(entry)

    BASELINE_PATH.write_text(json.dumps(bdm_entries, indent=2))
    log.info("Baseline Data Model written to %s  (%d entries)", BASELINE_PATH, len(bdm_entries))


if __name__ == "__main__":
    main()
