"""
Phase 1 — LLM-driven MDRM-to-SoR alignment assessment.

For each MDRM field, assembles bilateral structured context
(MDRM definition + SoR candidate fields), calls a local Ollama
model, and writes the initial AlignmentRecord to alignment.db.

Usage:
    python code/assess.py
    python code/assess.py --model qwen2.5:14b
    python code/assess.py --debug
"""
# ─────────────────────────────────────────────────────
# Author   : Amit Dixit
# GitHub   : https://github.com/inbravo
# Web      : https://inbravo.github.io
# LinkedIn : https://www.linkedin.com/in/inbravo/
# ─────────────────────────────────────────────────────
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import ollama

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "_shared"))
import logging_config  # noqa: E402

from db import init_db, upsert_record
from model import AlignmentRecord, GapType, HumanStatus, MDRMField, SoRField

log = logging.getLogger("bfsi.regulatory.assess")

# ── constants ─────────────────────────────────────────────────────────────────

DEFAULT_MODEL = "qwen2.5"
# Thinking/reasoning mode is great for interactive use but costs 5+ min/field
# on a 16 GB Mac in batch mode. Disabled by default; enable with --think.
THINK = False

DB_PATH = ROOT / "alignment.db"
MDRM_PATH = ROOT / "data" / "mdrm_rc_e.json"
SOR_PATH = ROOT / "data" / "sor_core_banking.json"


# ── model checks ──────────────────────────────────────────────────────────────

def _check_model(model: str) -> None:
    """
    Verify the requested Ollama model is available locally.
    Pulls it automatically if missing, so the demo runs end-to-end.
    """
    available = {m.model.split(":")[0] for m in ollama.list().models}
    base = model.split(":")[0]
    if base not in available:
        log.info("Model %s not found locally — pulling from Ollama registry …", model)
        ollama.pull(model)


# ── data loading ──────────────────────────────────────────────────────────────

def _load_mdrm(path: Path) -> dict[str, MDRMField]:
    """Return MDRM fields keyed by field code."""
    raw = json.loads(path.read_text())
    out: dict[str, MDRMField] = {}
    for item in raw:
        out[item["code"]] = MDRMField(
            code=item["code"],
            name=item["name"],
            schedule=item["schedule"],
            field_type=item["field_type"],
            definition=item["definition"],
            calculation=item["calculation"],
            boundary=item["boundary"],
            unit=item["unit"],
            data_type=item["data_type"],
            effective_date=item["effective_date"],
            sor_candidates=item.get("sor_candidates", []),
        )
    return out


def _load_sor(path: Path) -> dict[str, SoRField]:
    """Return SoR fields keyed by field_name."""
    raw = json.loads(path.read_text())
    out: dict[str, SoRField] = {}
    for item in raw:
        out[item["field_name"]] = SoRField(
            system=item["system"],
            field_name=item["field_name"],
            description=item["description"],
            data_type=item["data_type"],
            unit=item["unit"],
            update_frequency=item["update_frequency"],
            nullable=item["nullable"],
            notes=item.get("notes", ""),
        )
    return out


# ── prompt construction ───────────────────────────────────────────────────────

_SYSTEM_PROMPT = """You are a regulatory reporting data specialist with deep knowledge
of the Federal Reserve's Micro Data Reference Manual (MDRM) and US bank core banking
systems. You assess the alignment between an MDRM regulatory field and candidate System
of Record (SoR) fields.

Identify the PRIMARY gap dimension from exactly these options:
  DEFINITION  — the two fields describe fundamentally different concepts
  CALCULATION — formula, aggregation, or computation method differs
  BOUNDARY    — scope, inclusion/exclusion conditions differ
  COVERAGE    — SoR field is null, missing, or incomplete for the full MDRM population
  RANGE       — unit, scale, denomination, or valid-value range differs
  NO_GAP      — direct lift, no transformation required

Respond ONLY with valid JSON in this exact shape:
{
  "gap_type": "<one of the six values above>",
  "gap_description": "<2-4 sentences explaining the gap, citing specific field attributes>",
  "confidence": <integer 0-100>
}"""


def _build_user_prompt(mdrm: MDRMField, sor_candidates: list[SoRField]) -> str:
    sor_block = json.dumps(
        [
            {
                "system": s.system,
                "field_name": s.field_name,
                "description": s.description,
                "data_type": s.data_type,
                "unit": s.unit,
                "nullable": s.nullable,
                "notes": s.notes,
            }
            for s in sor_candidates
        ],
        indent=2,
    )

    return f"""## MDRM Field

Code        : {mdrm.code}
Name        : {mdrm.name}
Schedule    : {mdrm.schedule}
Field type  : {mdrm.field_type}
Unit        : {mdrm.unit}
Data type   : {mdrm.data_type}
Effective   : {mdrm.effective_date}

Definition  :
{mdrm.definition}

Calculation :
{mdrm.calculation}

Boundary    :
{mdrm.boundary}

## Candidate SoR Fields

{sor_block}

Assess the alignment between the MDRM field above and the SoR candidate fields.
Return JSON only."""


# ── LLM call ──────────────────────────────────────────────────────────────────

def _assess_one(mdrm: MDRMField, sor_candidates: list[SoRField], model: str,
                think: bool = False) -> dict:
    """
    Call Ollama for one MDRM field and return the parsed JSON response.

    Args:
        mdrm: the MDRM field to assess
        sor_candidates: list of SoR fields to compare against
        model: Ollama model name
        think: enable thinking/reasoning mode (slow on 16 GB — off by default)

    Returns:
        dict with keys: gap_type, gap_description, confidence
    """
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": _build_user_prompt(mdrm, sor_candidates)},
    ]
    response = ollama.chat(model=model, messages=messages, format="json", think=think)

    # thinking models (gemma4 etc.) may return content in thinking field when
    # format='json' and think=True; content is the JSON portion
    raw = (response.message.content or "").strip()
    if not raw and hasattr(response.message, "thinking"):
        # last resort: try to extract JSON block from thinking trace
        import re
        thinking = response.message.thinking or ""
        m = re.search(r"\{.*\}", thinking, re.DOTALL)
        raw = m.group(0) if m else ""

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("JSON parse failed for %s — raw: %s", mdrm.code, raw[:200])
        parsed = {
            "gap_type": "BOUNDARY",
            "gap_description": f"LLM response could not be parsed: {raw[:100]}",
            "confidence": 0,
        }
    return parsed


# ── main ──────────────────────────────────────────────────────────────────────

def main(model: str = DEFAULT_MODEL, think: bool = THINK, reset: bool = False) -> None:
    logging_config.setup()
    log.info("Starting MDRM alignment assessment (model=%s, think=%s)", model, think)

    _check_model(model)
    init_db(DB_PATH)

    if reset:
        import sqlite3 as _sq
        with _sq.connect(DB_PATH) as con:
            con.execute(
                "UPDATE alignment_records SET human_status='OPEN', steward_note=NULL, "
                "final_confidence=NULL, agreed_by=NULL, agreed_at=NULL"
            )
        log.info("All steward decisions reset to OPEN")

    mdrm_fields = _load_mdrm(MDRM_PATH)
    sor_fields = _load_sor(SOR_PATH)
    log.info("Loaded %d MDRM fields, %d SoR fields", len(mdrm_fields), len(sor_fields))

    for code, mdrm in mdrm_fields.items():
        candidates = [sor_fields[f] for f in mdrm.sor_candidates if f in sor_fields]
        if not candidates:
            log.warning("No SoR candidates for %s — skipping", code)
            continue

        log.info("Assessing %s — %s …", code, mdrm.name)
        result = _assess_one(mdrm, candidates, model, think=think)

        # normalise gap_type — LLM sometimes returns lowercase
        raw_gap = result.get("gap_type", "BOUNDARY").upper()
        try:
            gap = GapType(raw_gap)
        except ValueError:
            gap = GapType.BOUNDARY
            log.warning("Unknown gap_type '%s' for %s — defaulted to BOUNDARY", raw_gap, code)

        confidence = max(0, min(100, int(result.get("confidence", 50))))

        record = AlignmentRecord(
            mdrm_code=code,
            sor_fields=", ".join(mdrm.sor_candidates),
            gap_type=gap,
            gap_description=result.get("gap_description", ""),
            llm_confidence=confidence,
            human_status=HumanStatus.OPEN,
        )
        upsert_record(DB_PATH, record)
        log.info("  → %s  confidence=%d", gap.value, confidence)

    total = len(mdrm_fields)
    log.info("Assessment complete — %d records written to %s", total, DB_PATH)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MDRM alignment assessment via Ollama")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
    parser.add_argument("--think", action="store_true",
                        help="Enable thinking/reasoning mode (slow on 16 GB — off by default)")
    parser.add_argument("--reset", action="store_true",
                        help="Reset all steward decisions to OPEN before re-assessing")
    parser.add_argument("--debug", action="store_true", help="Enable DEBUG logging")
    args = parser.parse_args()

    if args.debug:
        logging_config.setup(level=logging.DEBUG)
    else:
        logging_config.setup()

    main(model=args.model, think=args.think, reset=args.reset)
