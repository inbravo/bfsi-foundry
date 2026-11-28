# Context — regulatory / mdrm-alignment / 2026-11

## Problem

Banks file regulatory reports (Call Report, FR Y-9C) where every field is defined by MDRM — the Fed's Micro Data Reference Manual. Each MDRM field has a precise definition, calculation formula, boundary conditions, and valid value range.

Internally, banks use Systems of Record (core banking, sub-G/L, CDM) with their own field names and business definitions. The vocabulary gap between MDRM and the SoR is real, expensive, and rediscovered every reporting cycle because the alignment decisions are never persisted.

**Persona:** Data steward preparing to negotiate a gap finding with a retail banking business line.

## Approach

Structured context engineering — not RAG over documents, not an ontology.

| Step | What |
|------|------|
| 1 | MDRM fields encoded as structured JSON: code, name, definition, calculation, boundary, range, unit |
| 2 | SoR fields encoded as structured JSON: system, field, description, type, unit |
| 3 | LLM receives both records as bilateral context, assesses gap type + confidence |
| 4 | Data steward reviews via CLI: accept / modify (with note) / defer |
| 5 | Decisions written to SQLite alignment store with provenance |
| 6 | HTML governance report generated from alignment store |

**Feedback loop:** LLM gives initial assessment and confidence. Human decision + note is fed back to LLM for re-assessment. Confidence reflects both LLM reasoning and human judgment.

## Scope — Wave 1

**Report:** FFIEC 031/041 Schedule RC-E (Deposit Liabilities)  
**SoR baseline:** Synthetic core banking schema (DDA, MMDA, CD tables)  
**MDRM fields:** ~12 key deposit fields  
**Gap dimensions:** Definition · Calculation · Boundary · Coverage · Range

## Knowledge sources

- MDRM: `data/mdrm_rc_e.json` — 12 synthetic-but-realistic MDRM fields
- SoR: `data/sor_core_banking.json` — 18 synthetic SoR field definitions

## Code

| File | Purpose |
|------|---------|
| `code/model.py` | MDRMField, SoRField, AlignmentRecord, GapType dataclasses |
| `code/assess.py` | LLM alignment assessment via Ollama |
| `code/steward.py` | Interactive CLI — review, accept, modify, defer |
| `code/report.py` | HTML governance report from alignment store |

## Output

- `html/gap-report.html` — governance-ready alignment report
