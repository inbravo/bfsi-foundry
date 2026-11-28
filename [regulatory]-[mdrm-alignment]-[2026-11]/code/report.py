"""
Phase 3 — HTML report generation.

Reads alignment.db + data/dq_violations.json + data/baseline.json
and writes three governance-ready HTML files to docs/regulatory-mdrm-alignment-2026-11/
at the repo root (served by GitHub Pages):

  gap-report.html          — MDRM alignment status (all records)
  dq-violations.html       — DQ violations with regulatory citations
  baseline-data-model.html — Formal BDM specification

Light colour theme consistent with docs/regulatory-mdrm-alignment-2026-11/index.html.

Usage:
    python code/report.py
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
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "_shared"))
import logging_config  # noqa: E402

from db import get_records
from model import GapType, HumanStatus

log = logging.getLogger("bfsi.regulatory.report")

DB_PATH = ROOT / "alignment.db"
HTML_DIR = ROOT.parent / "docs" / "regulatory-mdrm-alignment-2026-11"
MDRM_PATH = ROOT / "data" / "mdrm_rc_e.json"
VIOLATIONS_PATH = ROOT / "data" / "dq_violations.json"
BASELINE_PATH = ROOT / "data" / "baseline.json"

# ── shared CSS ────────────────────────────────────────────────────────────────

_SHARED_CSS = """
  :root {
    --bg:      #ffffff;
    --bg2:     #f8fafc;
    --bg3:     #f1f5f9;
    --border:  #e2e8f0;
    --accent:  #1e40af;
    --accent2: #1d4ed8;
    --text:    #1e293b;
    --muted:   #64748b;
    --heading: #0f172a;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    font-size: 14px;
    background: var(--bg);
    color: var(--text);
    line-height: 1.6;
  }
  .page { max-width: 1100px; margin: 0 auto; padding: 32px 24px 64px; }
  h1 { font-size: 1.6rem; color: var(--heading); font-weight: 700; margin-bottom: 4px; }
  h2 { font-size: 1.1rem; color: var(--accent); font-weight: 600;
       margin: 32px 0 12px; border-bottom: 2px solid var(--border); padding-bottom: 6px; }
  .meta { color: var(--muted); font-size: 12px; margin-bottom: 24px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { background: var(--bg3); color: var(--heading); font-weight: 600;
       padding: 10px 12px; text-align: left; border-bottom: 2px solid var(--border); }
  td { padding: 9px 12px; border-bottom: 1px solid var(--border); vertical-align: top; }
  tr:hover td { background: var(--bg2); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 4px;
           font-size: 11px; font-weight: 600; }
  .gap-DEFINITION  { background:#fef9c3; color:#854d0e; }
  .gap-CALCULATION { background:#fee2e2; color:#991b1b; }
  .gap-BOUNDARY    { background:#dbeafe; color:#1d4ed8; }
  .gap-COVERAGE    { background:#ede9fe; color:#5b21b6; }
  .gap-RANGE       { background:#ffedd5; color:#9a3412; }
  .gap-NO_GAP      { background:#dcfce7; color:#15803d; }
  .status-AGREED   { background:#dcfce7; color:#15803d; }
  .status-MODIFIED { background:#dbeafe; color:#1d4ed8; }
  .status-OPEN     { background:#fef9c3; color:#854d0e; }
  .status-DEFERRED { background:#f1f5f9; color:#64748b; }
  .sev-HIGH   { background:#fee2e2; color:#991b1b; }
  .sev-MEDIUM { background:#ffedd5; color:#9a3412; }
  .sev-LOW    { background:#f1f5f9; color:#64748b; }
  .conf { font-weight: 700; }
  .conf-hi { color: #15803d; }
  .conf-mid { color: #d97706; }
  .conf-lo  { color: #dc2626; }
  .summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px,1fr));
                  gap: 12px; margin-bottom: 28px; }
  .stat-box { background: var(--bg2); border: 1px solid var(--border); border-radius: 8px;
              padding: 14px 16px; }
  .stat-box .num { font-size: 2rem; font-weight: 700; color: var(--accent); line-height: 1; }
  .stat-box .lbl { font-size: 11px; color: var(--muted); margin-top: 4px; }
  .note { font-style: italic; color: var(--muted); font-size: 12px; }
  code { background: var(--bg3); padding: 1px 5px; border-radius: 3px;
         font-family: 'Cascadia Code', 'Fira Code', monospace; font-size: 12px; }
  .callout { background: #eff6ff; border-left: 3px solid var(--accent);
             padding: 10px 14px; border-radius: 4px; margin: 16px 0; font-size: 13px; }
"""


def _html_wrapper(title: str, body: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>{_SHARED_CSS}</style>
</head>
<body>
<div class="page">
{body}
<p class="meta" style="margin-top:48px;">Generated {ts} · MDRM Alignment Workbench · Wave 1 RC-E</p>
</div>
</body>
</html>"""


def _conf_class(c: int) -> str:
    if c >= 80:
        return "conf conf-hi"
    if c >= 60:
        return "conf conf-mid"
    return "conf conf-lo"


# ── gap-report.html ───────────────────────────────────────────────────────────

def _build_gap_report(records) -> str:
    mdrm_index = {item["code"]: item for item in json.loads(MDRM_PATH.read_text())}

    total = len(records)
    agreed = sum(1 for r in records if r.human_status.value == "AGREED")
    modified = sum(1 for r in records if r.human_status.value == "MODIFIED")
    deferred = sum(1 for r in records if r.human_status.value == "DEFERRED")
    open_ = sum(1 for r in records if r.human_status.value == "OPEN")
    avg_conf = int(sum(
        (r.final_confidence or r.llm_confidence) for r in records
    ) / max(total, 1))

    gap_counts: dict[str, int] = {}
    for r in records:
        gap_counts[r.gap_type.value] = gap_counts.get(r.gap_type.value, 0) + 1

    rows_html = ""
    for r in sorted(records, key=lambda x: x.mdrm_code):
        meta = mdrm_index.get(r.mdrm_code, {})
        conf = r.final_confidence if r.final_confidence is not None else r.llm_confidence
        note_cell = f'<span class="note">{r.steward_note}</span>' if r.steward_note else ""
        rows_html += f"""
        <tr>
          <td><code>{r.mdrm_code}</code></td>
          <td>{meta.get('name','')}</td>
          <td><span class="badge gap-{r.gap_type.value}">{r.gap_type.value}</span></td>
          <td>{r.gap_description}</td>
          <td><span class="{_conf_class(conf)}">{conf}</span></td>
          <td><span class="badge status-{r.human_status.value}">{r.human_status.value}</span></td>
          <td>{note_cell}</td>
        </tr>"""

    gap_summary = " · ".join(
        f'<span class="badge gap-{g}">{g}: {c}</span>'
        for g, c in sorted(gap_counts.items())
    )

    body = f"""
<h1>MDRM Alignment Gap Report</h1>
<p class="meta">Schedule RC-E · Deposit Liabilities · Wave 1 · {total} fields assessed</p>

<div class="summary-grid">
  <div class="stat-box"><div class="num">{total}</div><div class="lbl">Fields assessed</div></div>
  <div class="stat-box"><div class="num">{agreed + modified}</div><div class="lbl">Steward agreed / modified</div></div>
  <div class="stat-box"><div class="num">{open_}</div><div class="lbl">Pending review</div></div>
  <div class="stat-box"><div class="num">{deferred}</div><div class="lbl">Deferred</div></div>
  <div class="stat-box"><div class="num">{avg_conf}</div><div class="lbl">Avg confidence</div></div>
</div>

<div class="callout">Gap distribution: {gap_summary}</div>

<h2>Alignment Records</h2>
<table>
  <thead>
    <tr>
      <th>MDRM Code</th><th>Field Name</th><th>Gap Type</th>
      <th>Gap Description</th><th>Confidence</th><th>Status</th><th>Steward Note</th>
    </tr>
  </thead>
  <tbody>{rows_html}</tbody>
</table>"""

    return _html_wrapper("MDRM Gap Report — RC-E", body)


# ── dq-violations.html ────────────────────────────────────────────────────────

def _build_dq_report(violations: list[dict]) -> str:
    total = len(violations)
    high = sum(1 for v in violations if v["severity"] == "HIGH")
    medium = sum(1 for v in violations if v["severity"] == "MEDIUM")
    low = sum(1 for v in violations if v["severity"] == "LOW")

    by_code: dict[str, list[dict]] = {}
    for v in violations:
        by_code.setdefault(v["mdrm_code"], []).append(v)

    sections_html = ""
    for code in sorted(by_code.keys()):
        viols = by_code[code]
        rows = ""
        for v in viols:
            rows += f"""
        <tr>
          <td><code>{v['account_id']}</code></td>
          <td><code>{v['rule_id']}</code></td>
          <td>{v['field_tested']}</td>
          <td><code>{v['actual_value']}</code></td>
          <td>{v['expected']}</td>
          <td><span class="badge sev-{v['severity']}">{v['severity']}</span></td>
          <td><span class="note">{v['regulatory_ref']}</span></td>
        </tr>"""
        sections_html += f"""
<h2>{code} — {len(viols)} violation{'s' if len(viols) != 1 else ''}</h2>
<table>
  <thead>
    <tr>
      <th>Account</th><th>Rule</th><th>Field Tested</th>
      <th>Actual Value</th><th>Expected</th><th>Severity</th><th>Regulatory Ref</th>
    </tr>
  </thead>
  <tbody>{rows}</tbody>
</table>"""

    body = f"""
<h1>DQ Violations — MDRM RC-E</h1>
<p class="meta">Phase 2 evaluation · {total} violations across {len(by_code)} MDRM fields · 30 synthetic accounts</p>

<div class="summary-grid">
  <div class="stat-box"><div class="num">{total}</div><div class="lbl">Total violations</div></div>
  <div class="stat-box"><div class="num">{high}</div><div class="lbl">HIGH severity</div></div>
  <div class="stat-box"><div class="num">{medium}</div><div class="lbl">MEDIUM severity</div></div>
  <div class="stat-box"><div class="num">{low}</div><div class="lbl">LOW severity</div></div>
  <div class="stat-box"><div class="num">{len(by_code)}</div><div class="lbl">MDRM fields affected</div></div>
</div>

<div class="callout">
  Violations are derived from agreed alignment records. Each rule cites the specific
  MDRM boundary or calculation condition that the SoR field fails to satisfy.
  Remediation actions should be agreed between the data steward and the responsible business line.
</div>
{sections_html}"""

    return _html_wrapper("DQ Violations — MDRM RC-E", body)


# ── baseline-data-model.html ──────────────────────────────────────────────────

def _build_bdm_report(entries: list[dict]) -> str:
    total = len(entries)
    high_conf = sum(1 for e in entries if e["confidence"] >= 80)

    rows_html = ""
    for e in entries:
        sor_names = ", ".join(
            f'<code>{s["field_name"]}</code> <span class="note">({s["system"]})</span>'
            for s in e.get("sor_sources", [])
        )
        conf = e["confidence"]
        steward_note = f'<br/><span class="note">{e["steward_note"]}</span>' if e.get("steward_note") else ""
        agreed_info = (
            f'{e.get("agreed_by","—")} · {e.get("agreed_at","")[:10]}'
            if e.get("agreed_at") else "—"
        )
        rows_html += f"""
        <tr>
          <td><code>{e['mdrm_code']}</code></td>
          <td>{e['mdrm_name']}<br/>
            <span class="note">{e['schedule']} · {e['field_type']}</span>
          </td>
          <td><span class="badge gap-{e['gap_type']}">{e['gap_type']}</span></td>
          <td>{sor_names}</td>
          <td>{e['transform_rule']}{steward_note}</td>
          <td><span class="note" style="font-size:11px">{e['boundary_note'][:120]}…</span></td>
          <td><span class="{_conf_class(conf)}">{conf}</span></td>
          <td><span class="badge status-{e['status']}">{e['status']}</span><br/>
            <span class="note">{agreed_info}</span>
          </td>
        </tr>"""

    body = f"""
<h1>Baseline Data Model — MDRM RC-E</h1>
<p class="meta">Formal mapping specification · {total} agreed fields · Schedule RC-E Deposit Liabilities</p>

<div class="summary-grid">
  <div class="stat-box"><div class="num">{total}</div><div class="lbl">Agreed mappings</div></div>
  <div class="stat-box"><div class="num">{high_conf}</div><div class="lbl">High confidence (≥80)</div></div>
  <div class="stat-box"><div class="num">{total - high_conf}</div><div class="lbl">Review recommended</div></div>
</div>

<div class="callout">
  This specification is generated from steward-agreed alignment records.
  Each row represents the authoritative mapping between an MDRM field and its System of Record source(s),
  including the agreed transform rule and boundary conditions.
  It serves as the reference design for the regulatory reporting data pipeline.
</div>

<h2>Field Mappings</h2>
<table>
  <thead>
    <tr>
      <th>MDRM Code</th><th>Field Name</th><th>Gap Type</th>
      <th>SoR Source(s)</th><th>Transform Rule</th><th>Boundary Note</th>
      <th>Confidence</th><th>Status / Agreed</th>
    </tr>
  </thead>
  <tbody>{rows_html}</tbody>
</table>"""

    return _html_wrapper("Baseline Data Model — MDRM RC-E", body)


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    logging_config.setup()
    HTML_DIR.mkdir(exist_ok=True)

    # gap report — all records from alignment.db
    all_records = get_records(DB_PATH)
    if not all_records:
        log.warning("alignment.db is empty. Run assess.py first, then steward.py.")
    gap_html = _build_gap_report(all_records)
    (HTML_DIR / "gap-report.html").write_text(gap_html)
    log.info("Written html/gap-report.html  (%d records)", len(all_records))

    # DQ violations
    if VIOLATIONS_PATH.exists():
        violations = json.loads(VIOLATIONS_PATH.read_text())
        dq_html = _build_dq_report(violations)
        (HTML_DIR / "dq-violations.html").write_text(dq_html)
        log.info("Written html/dq-violations.html  (%d violations)", len(violations))
    else:
        log.warning("No violations file found. Run dq_rules.py first.")

    # BDM
    if BASELINE_PATH.exists():
        entries = json.loads(BASELINE_PATH.read_text())
        bdm_html = _build_bdm_report(entries)
        (HTML_DIR / "baseline-data-model.html").write_text(bdm_html)
        log.info("Written html/baseline-data-model.html  (%d entries)", len(entries))
    else:
        log.warning("No baseline file found. Run baseline.py first.")


if __name__ == "__main__":
    main()
