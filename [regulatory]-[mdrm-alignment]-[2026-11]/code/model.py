"""
Data model — dataclasses and enums for the MDRM alignment workbench.

Represents the three-layer structure:
  MDRM field  <-->  SoR field  <-->  Alignment record (with provenance)

DQ rules and violations extend from agreed alignment records.
"""
# ─────────────────────────────────────────────────────
# Author   : Amit Dixit
# GitHub   : https://github.com/inbravo
# Web      : https://inbravo.github.io
# LinkedIn : https://www.linkedin.com/in/inbravo/
# ─────────────────────────────────────────────────────
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ── enumerations ─────────────────────────────────────────────────────────────

class GapType(str, Enum):
    """Five gap dimensions + no-gap sentinel."""
    DEFINITION = "DEFINITION"   # the two fields describe different concepts
    CALCULATION = "CALCULATION" # formula / aggregation mismatch
    BOUNDARY = "BOUNDARY"       # scope / inclusion-exclusion rule mismatch
    COVERAGE = "COVERAGE"       # SoR field is null / incomplete for the MDRM population
    RANGE = "RANGE"             # unit, scale, or valid-value range mismatch
    NO_GAP = "NO_GAP"           # direct lift, no transformation required


class FieldType(str, Enum):
    """MDRM field computation type."""
    LIFT = "lift"       # direct read from a single SoR field
    COMPUTED = "computed"   # derived from SoR fields via a formula
    DERIVED = "derived"     # sum of other MDRM fields (hierarchical)


class HumanStatus(str, Enum):
    """Data steward decision on an alignment record."""
    OPEN = "OPEN"       # LLM assessment exists, steward has not reviewed
    AGREED = "AGREED"   # steward accepted LLM assessment as-is
    MODIFIED = "MODIFIED"   # steward added a note; LLM re-scored with note
    DEFERRED = "DEFERRED"   # steward deferred — requires further business-line input


# ── domain objects ────────────────────────────────────────────────────────────

@dataclass
class MDRMField:
    """
    One MDRM field from the Fed's Micro Data Reference Manual.

    Args:
        code: MDRM code, e.g. RCON2200
        name: human-readable field name
        schedule: Call Report schedule, e.g. RC-E
        field_type: lift | computed | derived
        definition: regulatory prose definition
        calculation: formula or aggregation rule
        boundary: inclusion/exclusion conditions
        unit: Thousands USD, Count, etc.
        data_type: Amount | Rate | Flag | Code
        effective_date: date the field became reportable (ISO-8601)
        sor_candidates: SoR field names that may map to this field
    """
    code: str
    name: str
    schedule: str
    field_type: FieldType
    definition: str
    calculation: str
    boundary: str
    unit: str
    data_type: str
    effective_date: str
    sor_candidates: list[str] = field(default_factory=list)


@dataclass
class SoRField:
    """
    One field from a core banking System of Record.

    Args:
        system: source system name, e.g. CoreBanking_DDA
        field_name: internal field identifier
        description: business description from data dictionary
        data_type: SQL type string, e.g. DECIMAL(18,2)
        unit: Full USD | Code | Flag | Count
        update_frequency: how often the field is refreshed
        nullable: whether the field is nullable in the SoR
        notes: additional context, known issues, caveats
    """
    system: str
    field_name: str
    description: str
    data_type: str
    unit: str
    update_frequency: str
    nullable: bool
    notes: str = ""


@dataclass
class AlignmentRecord:
    """
    Persisted record of one MDRM-to-SoR alignment decision.

    One record per MDRM field.  LLM produces the initial assessment;
    the human steward reviews and optionally adds a note; LLM re-scores
    with the note if the steward modifies the record.

    Args:
        mdrm_code: MDRM field code (primary key)
        sor_fields: SoR field names assessed (comma-separated)
        gap_type: assessed gap dimension
        gap_description: LLM narrative explaining the gap
        llm_confidence: LLM initial confidence 0–100
        human_status: OPEN | AGREED | MODIFIED | DEFERRED
        steward_note: human clarification added when status = MODIFIED
        final_confidence: confidence after steward feedback (may equal llm_confidence)
        agreed_by: OS username of the steward who last acted
        agreed_at: ISO-8601 timestamp of last human action
    """
    mdrm_code: str
    sor_fields: str
    gap_type: GapType
    gap_description: str
    llm_confidence: int
    human_status: HumanStatus = HumanStatus.OPEN
    steward_note: Optional[str] = None
    final_confidence: Optional[int] = None
    agreed_by: Optional[str] = None
    agreed_at: Optional[str] = None


@dataclass
class DQRule:
    """
    A data quality rule derived from an agreed alignment record.

    Args:
        mdrm_code: MDRM field this rule validates
        rule_id: unique identifier, e.g. DQ-RCON2200-001
        description: human-readable rule statement
        field_tested: SoR field(s) the rule checks
        rule_type: RANGE | BOUNDARY | COVERAGE | CALCULATION
        regulatory_ref: cite from MDRM or CFR, e.g. "12 CFR 337.6"
    """
    mdrm_code: str
    rule_id: str
    description: str
    field_tested: str
    rule_type: str
    regulatory_ref: str


@dataclass
class DQViolation:
    """
    One data quality rule failure found in the dummy deposit data.

    Args:
        account_id: account that failed the rule
        rule_id: rule that was violated
        mdrm_code: MDRM field affected
        field_tested: SoR field that triggered the violation
        actual_value: the value found (as string for display)
        expected: description of the expected condition
        severity: HIGH | MEDIUM | LOW
        regulatory_ref: cite from MDRM or CFR
    """
    account_id: str
    rule_id: str
    mdrm_code: str
    field_tested: str
    actual_value: str
    expected: str
    severity: str
    regulatory_ref: str
