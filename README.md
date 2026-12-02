# AR & FX Synchronization Engine

A bounded prototype of an **Accounts Receivable (AR) lifecycle and foreign-exchange (FX) synchronization engine** for a regional industrial-supply distributor. It tracks invoice aging across six reminder stages, freezes the exchange rate when an invoice is issued, drafts reminder notices with a pluggable "copilot", and **never contacts a customer until a named person approves the notice**. Every state change is written to an append-only, SHA-256-hashed audit log.

- **Course:** CEN 5035 Software Engineering — Final Project
- **Author:** Scarlett Valencia Pulido
- **Repository:** <https://github.com/scarlettval/ar-fx-sync-prototype>
- **Stack:** Python (FastAPI) + SQLite + React (Vite + Tailwind CSS)
- **Status:** Backend complete and covered by 54 automated tests. React frontend in progress (`frontend/`); until it lands, the demo runs through the interactive API docs at `/docs`.

---

## Table of Contents

1. [Problem & Stakeholders](#problem--stakeholders)
2. [What the Prototype Does](#what-the-prototype-does)
3. [Architecture](#architecture)
4. [Repository Layout](#repository-layout)
5. [Getting Started](#getting-started)
6. [Configuration](#configuration)
7. [API Overview](#api-overview)
8. [Demo Walkthrough](#demo-walkthrough)
9. [Running Tests](#running-tests)
10. [Sample Output](#sample-output)
11. [Validation & Issues Found](#validation--issues-found)
12. [Limitations & Risks](#limitations--risks)
13. [Use of AI Assistance](#use-of-ai-assistance)
14. [Reflection](#reflection)

---

## Problem & Stakeholders

The client sells heavy machinery, tools and energy equipment to contractors, including cross-border buyers who are invoiced in CAD and EUR. Discovery with the client's Operations Lead (documented in the Assignment 2 Solution Design Report) found:

| Pain point                                  | Baseline from discovery                                                                          |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Invoices age without structured follow-up   | Average DSO of **52.4 days** on Net-30 terms; **28%** of open invoices more than 45 days overdue |
| Exchange rates keyed in by hand             | Spot-rate drift cut margin by about **2.8%** on sampled FX lines (about $14,200 a year)          |
| Reminders sent ad hoc from personal inboxes | **6–8 hours a week** of manual spreadsheet and email work                                        |
| Missing or malformed PO numbers             | **18%** of invoices sent to contractor AP portals were rejected, costing 3–5 days of rework each |

| Role                         | Who                                   | Authority in this prototype                               |
| ---------------------------- | ------------------------------------- | --------------------------------------------------------- |
| Information provider         | Account Manager, client AP specialist | Creates invoices and supplies PO documents                |
| Candidate-output reviewer    | Account Manager                       | Reviews, edits, approves or rejects every draft reminder  |
| Action owner                 | Account Manager                       | Their approval is the only path to the outbox             |
| Result consumer              | Client AP team, CFO                   | Receive reminders; read the owed and FX-exposure metrics  |
| Consequential decision maker | CFO / Controller                      | Archival policy and overrides (recorded in the audit log) |

---

## What the Prototype Does

| Requirement                          | Capability                                                                                                                                                                                                                                           | Where                               |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| **FR-01** Multi-stage notifications  | Evaluates open invoices on six stages (**-7d, due, +1d, +7d, +14d, +30d**). Each `(invoice, stage)` pair is claimed once through a `UNIQUE` constraint, so re-running never duplicates a reminder. Paid, unissued and archived invoices are skipped. | `aging_service.py`                  |
| **FR-02** FX synchronization         | 60-minute rate cache. The rate is **locked permanently on issue**. Unrealized gain/loss is reported per invoice and across all open invoices without touching the locked values.                                                                     | `fx_service.py`                     |
| **FR-03** PO traceability            | A PO number is mandatory (API validation plus a database `CHECK`). It appears in every draft subject and body.                                                                                                                                       | `schemas.py`, `models.py`           |
| **FR-04** Dashboard metric           | `GET /metrics/monthly-owed` totals the open balance.                                                                                                                                                                                                 | `main.py`                           |
| **FR-05** Soft delete                | `DELETE` sets `archived_at`. The row is kept, hidden from active queries and audited.                                                                                                                                                                | `main.py`                           |
| **FR-06** Extraction & draft copilot | PO text is parsed into _suggested_ fields with a confidence score. The copilot writes stage- and tone-specific drafts. Both are swappable adapters with deterministic mocks.                                                                         | `po_extraction.py`, `copilot.py`    |
| **NFR-01** Human authority           | Drafts are inert (`pending_review`). Only `POST /workbench/approve-draft` queues a notice. Approval is blocked (409) if the invoice is paid, archived or changed since the draft, unless a real override reason is given.                            | `main.py`, `dispatch.py`            |
| **NFR-02** Provenance                | Every create, issue, payment, draft, approval, rejection and archive writes an audit row with old value, new value, actor and a SHA-256 hash. PO documents are hashed, and the hash can be linked to the invoice.                                    | `audit.py`                          |
| **NFR-05** Fault tolerance           | If the FX provider fails, the last cached rate is used and marked stale; with no cached rate the API returns 503. If the copilot fails, the run continues, the failure is logged, and the stage is retried on the next run.                          | `fx_service.py`, `aging_service.py` |

---

## Architecture

```mermaid
flowchart LR
    UI["React UI (in progress)<br/>or Swagger /docs"] -->|JSON over HTTP| API["FastAPI routers<br/>+ Pydantic validation"]
    API --> AGING["Aging engine<br/>6 stages + dedup"]
    API --> FX["FX service<br/>60m cache, lock on issue"]
    API --> GUARD["Approval guardrails<br/>paid / stale / archived -> 409"]
    AGING --> COPILOT["DraftCopilotService<br/>(mock)"]
    GUARD --> OUTBOX["DispatchGateway<br/>(mock outbox)"]
    API --> PO["PoExtractionAdapter<br/>(mock)"]
    FX --> FXP["FxProvider<br/>(mock)"]
    AGING & FX & GUARD & OUTBOX --> DB[("SQLite<br/>invoices, drafts, stage claims,<br/>outbox, audit_logs")]
```

Detailed design diagrams are in [`diagrams/architecture.mmd`](diagrams/architecture.mmd) and [`diagrams/uml.mmd`](diagrams/uml.mmd).

**Key design decisions**

- **Deterministic rules decide; the AI only drafts.** Stage timing, rate locking and the approval guards are plain code with tests. The copilot can only propose text that a person must approve.
- **Adapters with mock defaults.** The FX provider, copilot, dispatch and PO extraction each sit behind an interface, so the prototype runs offline with no API keys and gives repeatable demo results. Real providers plug in through environment variables.
- **Duplicate prevention in the database.** The `UNIQUE(invoice_id, aging_stage)` constraint is the final guard against duplicates, backed by a per-invoice lock and a savepoint per invoice.
- **Planned vs. implemented stack.** Assignment 2 targeted the client's on-premises Laravel ERP. The prototype uses FastAPI + SQLite + React so a reviewer can clone and run it in minutes without PHP, Composer, MySQL or Redis. Pydantic enforces the request contracts from the design report, and an in-memory cache stands in for Redis. The domain model, guardrails and API contracts carry over unchanged.

---

## Repository Layout

```
ar-fx-sync-prototype/
├── backend/
│   ├── main.py            # FastAPI app and all HTTP endpoints
│   ├── models.py          # SQLAlchemy tables
│   ├── schemas.py         # Pydantic request/response contracts and validation
│   ├── database.py        # Engine/session (DATABASE_URL, foreign keys on)
│   ├── config.py          # Environment-driven settings
│   ├── aging_service.py   # FR-01 stage engine and deduplication
│   ├── fx_service.py      # FR-02 cache, rate lock, variance; NFR-05 fallback
│   ├── copilot.py         # DraftCopilotService + mock
│   ├── dispatch.py        # DispatchGateway + mock outbox
│   ├── po_extraction.py   # PoExtractionAdapter + mock
│   ├── audit.py           # SHA-256 audit writer
│   ├── seed_demo.py       # Demo data covering every stage and exception
│   └── requirements.txt
├── tests/                 # 54 pytest tests, grouped by requirement
├── frontend/              # React + Vite + Tailwind (in progress)
├── diagrams/              # Mermaid architecture and UML diagrams
├── .env.example           # All configuration options with safe defaults
├── model_card.md          # System card: rules, risks, evidence, limitations
└── pytest.ini
```

---

## Getting Started

### Prerequisites

- **Python 3.11+** (developed and tested on 3.13)
- **Git**
- **Node.js 20.19+ or 22.12+**, only for the frontend once it is complete

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/scarlettval/ar-fx-sync-prototype.git
cd ar-fx-sync-prototype
python -m venv .venv
```

Activate it:

```powershell
.venv\Scripts\Activate.ps1        # Windows PowerShell
```

```bash
source .venv/bin/activate         # macOS / Linux
```

### 2. Install dependencies

```bash
pip install -r backend/requirements.txt
```

### 3. Load demo data (optional, recommended)

```bash
cd backend
python seed_demo.py --reset
```

This creates `backend/ar_engine.db` with 10 invoices: one at each aging stage (relative to today's date), plus a paid, an archived, an unissued and a partially paid invoice. `--reset` **deletes all existing rows** first. Leave it off to only add missing demo invoices.

### 4. Run the API

From `backend/`:

```bash
python -m uvicorn main:app --reload
```

Open **<http://127.0.0.1:8000/docs>** for the interactive API, or check <http://127.0.0.1:8000/health>.

> **Schema changes:** the app creates missing tables but does not alter existing ones. If you pull a version that changes `models.py`, stop the server, delete `backend/ar_engine.db`, and re-run the seed script.

---

## Configuration

Everything is optional; the defaults run fully offline. Set these as environment variables (see [`.env.example`](.env.example)):

| Variable                                                                            | Default                                       | Purpose                                                                      |
| ----------------------------------------------------------------------------------- | --------------------------------------------- | ---------------------------------------------------------------------------- |
| `DATABASE_URL`                                                                      | `sqlite:///./ar_engine.db`                    | Database location (relative to where uvicorn is started)                     |
| `FX_PROVIDER` / `COPILOT_PROVIDER` / `DISPATCH_PROVIDER` / `PO_EXTRACTION_PROVIDER` | `mock`                                        | Adapter selection. Only `mock` is implemented.                               |
| `PO_CONFIDENCE_THRESHOLD`                                                           | `0.8`                                         | Extractions below this are flagged `needs_review`                            |
| `CORS_ORIGINS`                                                                      | `http://localhost:5173,http://127.0.0.1:5173` | Browser origins allowed to call the API                                      |
| `ENABLE_DEMO_ENDPOINTS`                                                             | `true`                                        | Turns on `/api/v1/demo/*` (outage simulation). Turn off outside local demos. |

No secrets are required, and `.env` files are git-ignored.

---

## API Overview

All routes are under `/api/v1`. Full schemas are in `/docs`.

| Method & path                                                     | Purpose                                                                       |
| ----------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `POST /invoices`                                                  | Create a draft invoice (PO required)                                          |
| `GET /invoices` · `GET /invoices/{id}`                            | List (archived hidden unless `include_archived=true`) / fetch                 |
| `POST /invoices/{id}/issue`                                       | Issue and lock the FX rate                                                    |
| `POST /invoices/{id}/pay`                                         | Record a full or partial payment                                              |
| `DELETE /invoices/{id}`                                           | Soft delete (archive)                                                         |
| `GET /invoices/{id}/fx-variance`                                  | Unrealized FX gain/loss for one invoice                                       |
| `GET /fx/rate?base=USD&quote=CAD`                                 | Current cached rate and `is_stale` flag                                       |
| `POST /documents/extract-po`                                      | Suggest invoice fields from PO text (`content_text` or `content_base64`)      |
| `POST /aging/run`                                                 | Evaluate aging stages (optional `as_of_date` to simulate any day)             |
| `GET /workbench/drafts?draft_status=pending_review`               | Review queue                                                                  |
| `POST /workbench/approve-draft`                                   | Approve (optionally with edits or an override reason) and queue in the outbox |
| `POST /workbench/reject-draft`                                    | Reject with a required reason                                                 |
| `GET /outbox`                                                     | Notices queued after approval                                                 |
| `GET /metrics/monthly-owed` · `GET /metrics/fx-exposure`          | Dashboard metrics                                                             |
| `GET /audit-logs`                                                 | Read-only audit trail                                                         |
| `POST /demo/fx-outage` · `/demo/fx-rate` · `/demo/copilot-outage` | Demo-only fault and market simulation                                         |

---

## Demo Walkthrough

With the seed data loaded and the server running, use `/docs`:

**Normal path**

1. `POST /aging/run` with `{}`. Six drafts are created, one per stage. Run it again: `drafts_created: 0`, `duplicates_skipped: 6`.
2. `GET /workbench/drafts`. Each draft quotes its invoice and PO number and uses a stage-appropriate tone.
3. `POST /workbench/approve-draft` with `{"draft_id": 1, "actor_id": "account_manager", "edited_body": "..."}`. The response includes `was_edited` and `outbox_message_id`.
4. `GET /outbox`. Exactly one queued message, containing the edited text.
5. `GET /audit-logs`. The approval shows old and new text, actor and hash.

**Exception paths**

| Try this                                                                     | Expected result                                                    |
| ---------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| Approve the same draft again                                                 | `409` already approved                                             |
| Pay an invoice, then approve its draft                                       | `409` paid (an override reason can't bypass this)                  |
| Make a partial payment, then approve its draft                               | `409` invoice changed after the draft                              |
| ...then approve with `override_reason: "string"`                             | `422`: placeholder reasons are refused                             |
| ...then approve with a real reason (10+ characters)                          | `200`, with the reason in the audit log                            |
| `POST /invoices` with `po_number: "  "`                                      | `422`                                                              |
| `POST /demo/fx-rate` (USD→CAD 1.50), then `GET /invoices/{id}`               | Locked rate unchanged; `/fx-variance` shows the gain/loss          |
| `POST /demo/fx-outage {"enabled": true}`, then `GET /fx/rate`                | Last rate returned with `is_stale: true`                           |
| `POST /demo/copilot-outage {"enabled": true}`, then run aging on a new stage | `generation_failures: 1`; nothing claimed; succeeds after recovery |

---

## Running Tests

From the repository root, with the virtual environment active:

```bash
pytest
```

Each test runs against a fresh in-memory SQLite database, so tests never touch `ar_engine.db` or depend on each other.

| File                                                     | Covers                                                                                                                                  |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `test_aging_stages.py`                                   | FR-01: all six stage offsets, between-stage days, reruns, progression, skipped states, a concurrent-claim race, copilot outage (NFR-05) |
| `test_workbench.py`                                      | NFR-01: no dispatch before approval, edits, double approval, paid/stale/archived guards, placeholder overrides, reject flow             |
| `test_fx.py`                                             | FR-02 / NFR-05: rate lock under market moves, cache TTL, variance math, exposure, stale fallback, 503, unsupported pair                 |
| `test_po_extraction.py`                                  | FR-03 / FR-06: full and partial extraction, review flag, base64, binary input, size limit, provenance hash                              |
| `test_records_and_audit.py`                              | FR-05 / NFR-02: soft delete, audit coverage and hash integrity, read-only audit API, seed script                                        |
| `test_invoices_and_fx.py`, `test_aging_and_workbench.py` | Original smoke tests                                                                                                                    |

Current result: **54 passed**.

---

## Sample Output

Captured from the running API (Scenario A from the design report: invoice INV-1082 for $12,450, due 2026-11-24, aging run on 2026-12-01).

```text
POST /api/v1/invoices/1/issue  -> 200
{ "status": "issued", "exchange_rate_locked": 1.36, "total_foreign": 16932.0, "fx_locked_from_stale": false }

POST /api/v1/aging/run {"as_of_date": "2026-12-01"}  -> 200
{ "invoices_evaluated": 1, "drafts_created": 1, "draft_ids": [1], "duplicates_skipped": 0, "generation_failures": 0 }

GET /api/v1/workbench/drafts  -> 200   (draft 1)
  aging_stage:    +7d
  suggested_tone: firm_followup
  email_subject:  Past Due Notice (7 Days): INV-1082 (PO #PO-8841)
  email_body:     Your invoice is now 7 days past due. Please share a payment update or remittance details.
                  Invoice Number: INV-1082 | PO Number: PO-8841 | Due Date: 2026-11-24
                  Current Balance Due: 16932.00 CAD
  status:         pending_review

POST /api/v1/workbench/approve-draft {"draft_id": 1, "override_reason": "string"}  -> 422
  "Reason must be a real explanation of at least 10 characters, not a placeholder."

POST /api/v1/workbench/approve-draft {"draft_id": 1, "actor_id": "account_manager"}  -> 200
{ "draft_status": "approved", "was_edited": false, "outbox_message_id": 1,
  "message": "Draft approved and queued in the outbox." }

POST /api/v1/workbench/approve-draft {"draft_id": 1}  -> 409
{ "detail": "Draft is already in status 'approved' and cannot be approved again." }

# Market moves USD/CAD 1.36 -> 1.38 (invoice stays locked at 1.36)
GET /api/v1/invoices/1/fx-variance  -> 200
{ "locked_rate": 1.36, "current_rate": 1.38, "outstanding_foreign": 16932.0,
  "outstanding_base_at_current": 12269.57, "unrealized_gain_loss_base": -180.43 }

# FX provider outage
GET /api/v1/fx/rate?base=USD&quote=CAD  -> 200
{ "base_currency": "USD", "quote_currency": "CAD", "rate": 1.38, "is_stale": true }
```

---

## Validation & Issues Found

The prototype was built in short iterations: manual checks in Swagger first, then automated tests written against each requirement. Several defects were found only once real tests ran:

| #   | Finding                                                                                                          | How it was found                                                        | Fix                                                                                                          |
| --- | ---------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| 1   | Every new draft was flagged stale, so the **first** approval returned 409                                        | First automated aging test                                              | The aging run stamped `invoice.updated_at` after taking the draft snapshot. Both now use the same timestamp. |
| 2   | Swagger's default `override_reason: "string"` bypassed the stale check, which hid defect 1 during manual testing | Investigating why manual tests passed                                   | Override and reject reasons need 10+ characters and refuse common placeholders                               |
| 3   | A duplicate-stage error rolled back **every** draft earlier in the same run                                      | Code review while adding adapters; confirmed with a simulated race test | One savepoint per invoice                                                                                    |
| 4   | Aging defaulted to the UTC date, so evening runs evaluated "tomorrow"                                            | Smoke test of seed + aging found 1 draft instead of 6                   | Business dates use the local calendar day                                                                    |
| 5   | Reminders showed the full invoice total after a partial payment                                                  | Review of copilot output                                                | Remaining balance × locked rate                                                                              |
| 6   | `conftest.py` was malformed and tests shared the real database                                                   | First `pytest` run                                                      | Isolated in-memory database per test, with state reset between tests                                         |

Further evidence, false-positive/negative analysis and remaining risks are in [`model_card.md`](model_card.md).

---

## Limitations & Risks

**Not implemented / differs from the design report**

- **No authentication or RBAC (NFR-04).** `actor_id` is supplied by the caller, so the audit log records _who claimed_ to act, not a verified identity. Data is not encrypted at rest. A production version would need SSO, roles (Account Manager vs. CFO) and TLS.
- **No scheduler (FR-01).** The report specifies an hourly cron; the prototype runs aging when triggered (`POST /aging/run`), which also makes any date reproducible for demos.
- **All adapters are mocks.** The FX rates are fixed demo values, the copilot uses templates rather than an LLM, PO extraction is regex over plain text (no PDF/OCR), and the outbox never sends email.
- **FR-04** totals _all_ open balances rather than only those due in the current month, and has no drill-down route yet.
- **FR-05** allows archiving an invoice with a balance still due; the report restricts archival to paid invoices. Retention (7 years) is not enforced.
- **FR-03** PDF rendering of the PO and **NFR-06** print accessibility are out of scope until the frontend lands.
- **NFR-03** (≤400 ms at 30,000 rows) has not been load-tested.
- **Not audit-proof.** Audit hashes prove a row matches its content, but rows aren't chained, so a database administrator could delete a row without detection.
- **Single process only.** The in-memory FX cache and per-invoice locks assume one server process; the database constraint is the guard across processes.

**Risks**

- A stale FX rate may be locked onto an invoice during an outage. It is flagged (`fx_locked_from_stale`) but not blocked.
- Template drafts can't judge customer relationship context, so a reviewer must still read every draft.

---

## Use of AI Assistance

Generative AI (Claude Code) was used as a development assistant: proposing the action plan, adapters, tests and documentation, and diagnosing defects. Every change was reviewed, run against the test suite and exercised in Swagger before being committed. Notable AI-assisted outputs that were revised or rejected, and how they were validated, are recorded in [`model_card.md`](model_card.md#7-ai-assistance-log). The running system uses **no** generative model at runtime; the copilot is a deterministic template adapter.

---

## Reflection

Building the prototype showed that the hard part of "AI-assisted" AR is not generating text but **deciding when generated text is allowed to leave the building**. Most of the defects found were in guardrails that _looked_ correct in manual testing. Defect 2 is the clearest case: a default value in the testing tool silently satisfied a safety check, and only automated tests with deliberate failure cases exposed it. Keeping the stage logic, rate locking and approval rules deterministic made them testable and kept the AI component replaceable.

The main fairness and harm risks are in _who_ receives escalating reminders and _how_ they are worded. A rigid stage schedule treats a long-standing customer with a one-day delay the same as a chronic late payer, and automated firm language can damage relationships. That is why the design keeps a person responsible for every outbound message, records their edits and overrides, and makes the copilot easy to swap or disable. See the [model card](model_card.md) for the full analysis.
