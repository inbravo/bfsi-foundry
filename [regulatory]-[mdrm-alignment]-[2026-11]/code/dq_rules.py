"""
Phase 2 — DQ rule evaluation against dummy deposit data.

Derives executable data quality rules from agreed alignment records,
runs them against data/dummy_deposits.json, and writes violations to
data/dq_violations.json.

Each rule function is a plain Python predicate — no eval(), no dynamic
code generation.  Rules are keyed to the gap dimension and field type
identified in the alignment phase.

Usage:
    python code/dq_rules.py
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
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "_shared"))
import logging_config  # noqa: E402

from db import get_records
from model import DQRule, DQViolation, GapType, HumanStatus

log = logging.getLogger("bfsi.regulatory.dq_rules")

DEPOSITS_PATH = ROOT / "data" / "dummy_deposits.json"
VIOLATIONS_PATH = ROOT / "data" / "dq_violations.json"


# ── rule definitions ──────────────────────────────────────────────────────────
# Each rule: (DQRule metadata, check function(account) -> violation_detail | None)
# check returns None if the account passes, or a dict with actual_value + expected.

RuleSpec = tuple[DQRule, Callable[[dict], dict | None]]

_RULES: list[RuleSpec] = [

    # ── RCON2200 — Total deposits: accrued interest boundary ──────────────────
    (
        DQRule(
            mdrm_code="RCON2200",
            rule_id="DQ-RCON2200-001",
            description="MDRM RC-E requires accrued interest to be EXCLUDED from deposit totals. "
                        "DDA and MMDA systems embed accrued interest in eod_balance. "
                        "An interest-bearing account with null accrued_interest cannot be correctly netted.",
            field_tested="dda_accrued_interest",
            rule_type="BOUNDARY",
            regulatory_ref="MDRM RC-E Instructions: 'Exclude accrued but uncollected interest on deposits'",
        ),
        lambda a: (
            {"actual_value": "null", "expected": "non-null accrued_interest for interest-bearing DDA"}
            if a.get("system") == "CoreBanking_DDA"
               and a.get("dda_account_type") in ("NOW", "ATS", "IOLTA")
               and a.get("dda_accrued_interest") is None
            else None
        ),
    ),

    # ── RCON2210 — Noninterest-bearing DDA: calculation artefact ─────────────
    (
        DQRule(
            mdrm_code="RCON2210",
            rule_id="DQ-RCON2210-001",
            description="RCON2210 requires interest_rate = 0.0 exactly. Accounts with interest_rate = 0.001 "
                        "are functionally noninterest-bearing (2019 migration rounding artefact) but will be "
                        "incorrectly excluded from RCON2210 and double-excluded from RCON3187.",
            field_tested="dda_interest_rate",
            rule_type="CALCULATION",
            regulatory_ref="MDRM RCON2210 Boundary: 'Exclude accounts with any residual interest rate, however nominal'",
        ),
        lambda a: (
            {"actual_value": str(a.get("dda_interest_rate")),
             "expected": "0.0 (noninterest-bearing) or > 0.001 (interest-bearing)"}
            if a.get("system") == "CoreBanking_DDA"
               and a.get("dda_account_type") == "DDA"
               and 0 < (a.get("dda_interest_rate") or 0) <= 0.001
            else None
        ),
    ),

    # ── RCON2210 — Noninterest-bearing DDA: range (balance must be positive) ──
    (
        DQRule(
            mdrm_code="RCON2210",
            rule_id="DQ-RCON2210-002",
            description="All deposit balances reported in RCON2210 must be non-negative. "
                        "A negative DDA balance is an overdraft and must not be included in deposit totals.",
            field_tested="dda_eod_balance",
            rule_type="RANGE",
            regulatory_ref="MDRM RC-E General Instructions: deposit balances are non-negative amounts",
        ),
        lambda a: (
            {"actual_value": str(a.get("dda_eod_balance")), "expected": ">= 0"}
            if a.get("system") == "CoreBanking_DDA"
               and (a.get("dda_eod_balance") or 0) < 0
            else None
        ),
    ),

    # ── RCFD2365 — Brokered deposits: null coverage ───────────────────────────
    (
        DQRule(
            mdrm_code="RCFD2365",
            rule_id="DQ-RCFD2365-001",
            description="RCFD2365 requires brokered classification for ALL deposit accounts, "
                        "including those opened before the brokered_channel field was introduced in 2018. "
                        "Null brokered_channel means brokered status is unknown — these accounts cannot "
                        "be reliably included or excluded.",
            field_tested="dda_brokered_channel",
            rule_type="COVERAGE",
            regulatory_ref="12 CFR Part 337, Subpart B — brokered deposit classification required for all accounts",
        ),
        lambda a: (
            {"actual_value": "null",
             "expected": "DIRECT | BROKER | LISTING_SVC | RECIPROCAL | CUSTODY"}
            if a.get("system") == "CoreBanking_DDA"
               and a.get("dda_brokered_channel") is None
            else None
        ),
    ),

    (
        DQRule(
            mdrm_code="RCFD2365",
            rule_id="DQ-RCFD2365-002",
            description="CD source_channel null for pre-2018 accounts — brokered status unknown.",
            field_tested="cd_source_channel",
            rule_type="COVERAGE",
            regulatory_ref="12 CFR Part 337, Subpart B",
        ),
        lambda a: (
            {"actual_value": "null", "expected": "DIRECT | BROKER_DIRECT | LISTING_SERVICE | RECIPROCAL_NETWORK"}
            if a.get("system") == "CoreBanking_CD"
               and a.get("cd_source_channel") is None
            else None
        ),
    ),

    # ── RCON0352 — Savings deposits: maturity flag boundary ───────────────────
    (
        DQRule(
            mdrm_code="RCON0352",
            rule_id="DQ-RCON0352-001",
            description="RCON0352 covers only accounts WITHOUT a fixed maturity date. "
                        "An MMDA account with maturity_flag = Y is likely a time deposit "
                        "misclassified as savings.",
            field_tested="mmda_maturity_flag",
            rule_type="BOUNDARY",
            regulatory_ref="MDRM RCON0352: 'These accounts do not have a specified maturity date'",
        ),
        lambda a: (
            {"actual_value": "Y", "expected": "N (savings deposits have no maturity date)"}
            if a.get("system") == "CoreBanking_MMDA"
               and a.get("mmda_maturity_flag") == "Y"
            else None
        ),
    ),

    # ── RCON0352 — Savings deposits: Reg-D reclassification boundary ──────────
    (
        DQRule(
            mdrm_code="RCON0352",
            rule_id="DQ-RCON0352-002",
            description="Under the bank's internal policy, MMDA accounts with more than 6 "
                        "convenient withdrawals per month may require reclassification as "
                        "transaction accounts, removing them from RCON0352.",
            field_tested="mmda_monthly_withdrawals",
            rule_type="BOUNDARY",
            regulatory_ref="12 CFR Part 204 (Regulation D) and internal Reg-D monitoring policy",
        ),
        lambda a: (
            {"actual_value": str(a.get("mmda_monthly_withdrawals")), "expected": "<= 6 per month"}
            if a.get("system") == "CoreBanking_MMDA"
               and (a.get("mmda_monthly_withdrawals") or 0) > 6
            else None
        ),
    ),

    # ── RCON0352 — Savings deposits: negative balance range ───────────────────
    (
        DQRule(
            mdrm_code="RCON0352",
            rule_id="DQ-RCON0352-003",
            description="All savings deposit balances must be non-negative.",
            field_tested="mmda_eod_balance",
            rule_type="RANGE",
            regulatory_ref="MDRM RC-E General Instructions: deposit balances are non-negative amounts",
        ),
        lambda a: (
            {"actual_value": str(a.get("mmda_eod_balance")), "expected": ">= 0"}
            if a.get("system") == "CoreBanking_MMDA"
               and (a.get("mmda_eod_balance") or 0) < 0
            else None
        ),
    ),

    # ── RCON2200 — Foreign office boundary ───────────────────────────────────
    (
        DQRule(
            mdrm_code="RCON2200",
            rule_id="DQ-RCON2200-002",
            description="RCON (domestic prefix) must exclude deposits booked in foreign offices. "
                        "Accounts with office_type = FOREIGN or IBF must be excluded from all RCON-prefixed items.",
            field_tested="dda_office_type",
            rule_type="BOUNDARY",
            regulatory_ref="MDRM RC-E: 'Exclude deposits booked in foreign offices'",
        ),
        lambda a: (
            {"actual_value": str(a.get("dda_office_type")), "expected": "DOMESTIC"}
            if a.get("system") == "CoreBanking_DDA"
               and a.get("dda_office_type") in ("FOREIGN", "IBF")
            else None
        ),
    ),

    # ── RCON2604 — Jumbo CD denomination classification ───────────────────────
    (
        DQRule(
            mdrm_code="RCON2604",
            rule_id="DQ-RCON2604-001",
            description="The $100K threshold for RCON2604 applies to cd_face_amount at opening, "
                        "not to cd_eod_balance. A CD with denomination = RETAIL but current balance > $100K "
                        "must stay in RCON0349 (retail time deposits).",
            field_tested="cd_denomination / cd_eod_balance",
            rule_type="CALCULATION",
            regulatory_ref="MDRM RCON2604: 'threshold applies to original deposit amount at account opening'",
        ),
        lambda a: (
            {"actual_value": f"denomination=RETAIL, balance={a.get('cd_eod_balance')}",
             "expected": "If denomination=RETAIL, stays in RCON0349 regardless of current balance"}
            if a.get("system") == "CoreBanking_CD"
               and a.get("cd_denomination") == "RETAIL"
               and (a.get("cd_eod_balance") or 0) > 100_000
            else None
        ),
    ),
]


# ── evaluation engine ─────────────────────────────────────────────────────────

def _severity(gap_type: str) -> str:
    return {"CALCULATION": "HIGH", "BOUNDARY": "HIGH", "COVERAGE": "MEDIUM",
            "RANGE": "HIGH", "DEFINITION": "MEDIUM"}.get(gap_type, "LOW")


def evaluate(accounts: list[dict]) -> list[DQViolation]:
    violations: list[DQViolation] = []
    for rule, check_fn in _RULES:
        for account in accounts:
            detail = check_fn(account)
            if detail:
                violations.append(DQViolation(
                    account_id=account["account_id"],
                    rule_id=rule.rule_id,
                    mdrm_code=rule.mdrm_code,
                    field_tested=rule.field_tested,
                    actual_value=detail["actual_value"],
                    expected=detail["expected"],
                    severity=_severity(rule.rule_type),
                    regulatory_ref=rule.regulatory_ref,
                ))
    return violations


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    logging_config.setup()
    log.info("Loading deposit data from %s", DEPOSITS_PATH)
    accounts = json.loads(DEPOSITS_PATH.read_text())
    log.info("  %d accounts loaded", len(accounts))

    violations = evaluate(accounts)
    log.info("  %d violations found across %d rules", len(violations), len(_RULES))

    # group by severity for summary
    by_sev: dict[str, int] = {}
    for v in violations:
        by_sev[v.severity] = by_sev.get(v.severity, 0) + 1
    for sev, count in sorted(by_sev.items()):
        log.info("    %s: %d", sev, count)

    output = [vars(v) for v in violations]
    VIOLATIONS_PATH.write_text(json.dumps(output, indent=2))
    log.info("Violations written to %s", VIOLATIONS_PATH)


if __name__ == "__main__":
    main()
