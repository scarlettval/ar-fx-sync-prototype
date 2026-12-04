<p align="center"><img src="frontend/public/cribo-logo.png" alt="Cribo logo" width="96"></p>

# Cribo

**Cribo** is a bounded prototype of an **Accounts Receivable (AR) lifecycle and foreign-exchange (FX) synchronization engine** for a regional industrial-supply distributor (the demo company is the fictional *Equipment Inc.*). It tracks invoice aging across six reminder stages, freezes the exchange rate when an invoice is issued, drafts reminder notices with an LLM (Gemini or Claude) or offline templates, and **never contacts a customer until a named person approves the notice**. Every state change is written to an append-only, SHA-256-hashed audit log.

- **Course:** CEN 5035 Software Engineering — Final Project
- **Author:** Scarlett Valencia Pulido
- **Repository:** <https://github.com/scarlettval/ar-fx-sync-prototype>
- **Stack:** Python (FastAPI) + SQLite + React (Vite + Tailwind CSS)
- **Status:** Working end-to-end prototype: FastAPI backend with role-based sign-in, React frontend, and 102 automated tests.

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
15. [Contributing & License](#contributing--license)

---

## Problem & Stakeholders

The client sells heavy machinery, tools and energy equipment to contractors, including cross-border buyers who are invoiced in CAD and EUR. Discovery with the client's Operations Lead (documented in the Assignment 2 Solution Design Report) found:

| Pain point                                  | Baseline from discovery                                                                          |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Invoices age without structured follow-up   | Average DSO of **52.4 days** on Net-30 terms; **28%** of open invoices more than 45 days overdue |
| Exchange rates keyed in by hand             | Spot-rate drift cut margin by about **2.8%** on sampled FX lines (about $14,200 a year)          |
| Reminders sent ad hoc from personal inboxes | **6–8 hours a week** of manual spreadsheet and email work                                        |
| Missing or malformed PO numbers             | **18%** of invoices sent to contractor AP portals were rejected, costing 3–5 days of rework each |

| Role                         | Who                                   | Authority in this prototype                                    |
| ---------------------------- | ------------------------------------- | -------------------------------------------------------------- |
| Information provider         | Account Manager, client AP specialist | Creates invoices and supplies PO documents                     |
| Candidate-output reviewer    | Account Manager                       | Reviews, edits, approves or rejects every draft reminder       |
| Action owner                 | Account Manager                       | Their approval is the only path to the outbox                  |
| Result consumer              | Client AP team, CFO                   | Receive reminders; read the owed and FX-exposure metrics       |
| Consequential decision maker | CFO / Controller                      | The only role that can archive invoices; reads every dashboard |

---

## What the Prototype Does

| Requirement                          | Capability                                                                                                                                                                                                                                                   | Where                               |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------- |
| **FR-01** Multi-stage notifications  | Evaluates open invoices on six stages (**-7d, due, +1d, +7d, +14d, +30d**). Each `(invoice, stage)` pair is claimed once through a `UNIQUE` constraint, so re-running never duplicates a reminder. Paid, unissued and archived invoices are skipped.         | `aging_service.py`                  |
| **FR-02** FX synchronization         | 60-minute rate cache. The rate is **locked permanently on issue**. Unrealized gain/loss is reported per invoice and across all open invoices without touching the locked values.                                                                             | `fx_service.py`                     |
| **FR-03** PO traceability            | A PO number is mandatory (API validation plus a database `CHECK`). It appears in every draft subject and body.                                                                                                                                               | `schemas.py`, `models.py`           |
| **FR-04** Dashboard metric           | `GET /metrics/monthly-owed` sums `balance_due` of open, issued invoices **due in the current calendar month** (or the month of `as_of`). `GET /metrics/monthly-owed/invoices` is the drill-down list behind the number.                                      | `main.py`                           |
| **FR-05** Soft delete                | `DELETE` archives only **fully paid** invoices (balance 0); anything still owed returns 409. Archiving sets `archived_at`, keeps the row, hides it from active queries and audits the actor.                                                                 | `main.py`                           |
| **FR-06** Extraction & draft copilot | PO text is parsed into _suggested_ fields with a confidence score. The copilot writes stage- and tone-specific drafts with Gemini or Claude (`COPILOT_PROVIDER=gemini` / `claude`) or offline templates. Both sit behind swappable adapters.                 | `po_extraction.py`, `copilot.py`    |
| **NFR-01** Human authority           | Drafts are inert (`pending_review`). Only a **signed-in Account Manager** can approve, and approval is the only path to the outbox. It is blocked (409) if the invoice is paid, archived or changed since the draft, unless a real override reason is given. | `main.py`, `auth.py`, `dispatch.py` |
| **NFR-02** Provenance                | Every create, issue, payment, draft, approval, rejection and archive writes an audit row with old value, new value, actor and a SHA-256 hash. PO documents are hashed, and the hash can be linked to the invoice.                                            | `audit.py`                          |
| **NFR-04** Access control (partial)  | Sign-in with scrypt-hashed passwords and expiring bearer tokens (only their SHA-256 is stored). Role checks: Account Manager creates, issues, ages and approves; CFO archives. The audit actor always comes from the session, never the request.             | `auth.py`                           |
| **NFR-05** Fault tolerance           | If the FX provider fails, the last cached rate is used and marked stale; with no cached rate the API returns 503. If the copilot fails, the run continues, the failure is logged, and the stage is retried on the next run.                                  | `fx_service.py`, `aging_service.py` |

---

## Architecture

```mermaid
flowchart LR
    UI["React UI<br/>(Vite + Tailwind)"] -->|"JSON + bearer token"| AUTH["Sign-in & role checks"]
    AUTH --> API["FastAPI routers<br/>+ Pydantic validation"]
    API --> AGING["Aging engine<br/>6 stages + dedup"]
    API --> FX["FX service<br/>60m cache, lock on issue"]
    API --> GUARD["Approval guardrails<br/>paid / stale / archived -> 409"]
    AGING --> COPILOT["DraftCopilotService<br/>(Gemini, Claude or templates)"]
    GUARD --> OUTBOX["DispatchGateway<br/>(mock outbox)"]
    API --> PO["PoExtractionAdapter<br/>(plain-text parser)"]
    FX --> FXP["FxProvider<br/>(Frankfurter/ECB or fixed demo rates)"]
    AGING & FX & GUARD & OUTBOX & AUTH --> DB[("SQLite<br/>invoices, drafts, stage claims,<br/>outbox, users, sessions, audit_logs")]
```

Detailed design diagrams are in [`diagrams/architecture.mmd`](diagrams/architecture.mmd) and [`diagrams/uml.mmd`](diagrams/uml.mmd).

**Key design decisions**

- **Deterministic rules decide; the AI only drafts.** Stage timing, rate locking and the approval guards are plain code with tests. The copilot can only propose text that a person must approve.
- **Adapters with offline defaults.** The FX provider, copilot, dispatch and PO extraction each sit behind an interface. Out of the box they run offline with no API keys and give repeatable results (that is what the tests use). Set `COPILOT_PROVIDER=gemini` (or `claude`) for AI-written drafts and `FX_PROVIDER=frankfurter` for live European Central Bank rates.
- **The AI never handles the numbers.** The model writes only the subject line and opening paragraph, in the tone the stage table sets. Invoice number, PO, due date and balance are filled in by code from the database, so the model cannot misstate an amount. Refusals, errors and malformed answers count as a copilot outage (NFR-05).
- **Duplicate prevention in the database.** The `UNIQUE(invoice_id, aging_stage)` constraint is the final guard against duplicates, backed by a per-invoice lock and a savepoint per invoice.
- **Identity from the session, not the request.** Every write takes its actor from the signed-in user, so the audit log records verified people. Sign-in is deliberately small and isolated in `auth.py`, so a real deployment can swap in the client's SSO without changing the role checks.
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
│   ├── copilot.py         # DraftCopilotService: Gemini / Claude adapters + offline templates
│   ├── dispatch.py        # DispatchGateway + mock outbox
│   ├── po_extraction.py   # PoExtractionAdapter: plain-text PO parser
│   ├── audit.py           # SHA-256 audit writer
│   ├── auth.py            # Sign-in, sessions, role checks
│   ├── seed_demo.py       # Demo data covering every stage and exception
│   └── requirements.txt
├── tests/                 # 102 pytest tests, grouped by requirement
├── frontend/
│   └── src/
│       ├── pages/         # Dashboard, Invoices, Review Workbench, Outbox & Audit, Demo Controls, Login
│       ├── api.js         # fetch wrapper (bearer token, error handling)
│       └── ui.jsx         # shared components and badges
├── diagrams/              # Mermaid architecture and UML diagrams
├── .env.example           # All configuration options with safe defaults (copy to .env)
├── model_card.md          # System card: rules, risks, evidence, limitations
├── CONTRIBUTING.md        # How to run checks and the project's ground rules
├── LICENSE                # MIT
└── pytest.ini
```

---

## Getting Started

### Prerequisites

- **Python 3.11+** (developed and tested on 3.13)
- **Git**
- **Node.js 20.19+ or 22.12+** (for the frontend)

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

This creates `backend/ar_engine.db` with 10 invoices: one at each aging stage (relative to today's date), plus a paid, an archived, an unissued and a partially paid invoice. `--reset` **deletes all existing invoice data** first. Leave it off to only add missing demo invoices.

It also creates two demo users. Their password is the `DEMO_USER_PASSWORD` setting (default `demo-password`, see [Configuration](#configuration)):

| Username          | Role             | Can                                                                 |
| ----------------- | ---------------- | ------------------------------------------------------------------- |
| `account.manager` | Account Manager  | Create, issue and pay invoices; run aging; approve or reject drafts |
| `cfo`             | CFO / Controller | Read everything; archive fully paid invoices                        |

### 4. Run the API

From `backend/`:

```bash
python -m uvicorn main:app --reload
```

The API is at <http://127.0.0.1:8000> (health check: `/health`). To call it from `/docs`, use `POST /api/v1/auth/login`, then click **Authorize** and paste the `access_token`.

### 5. Run the frontend

In a second terminal, from the repository root:

```bash
cd frontend
npm install
npm run dev
```

Open **<http://localhost:5173>** and sign in. The dev server forwards `/api` to the backend on port 8000.

> **Schema changes:** the app creates missing tables but does not alter existing ones. If you pull a version that changes `models.py`, stop the server, delete `backend/ar_engine.db`, and re-run the seed script.

---

## Configuration

Everything is optional; the defaults run fully offline. To change a setting, copy the template and edit it:

```powershell
Copy-Item .env.example .env       # Windows PowerShell
```

```bash
cp .env.example .env              # macOS / Linux
```

The backend loads `.env` from the repository root at startup. Variables already set in your terminal take precedence over the file. Set `ENV_FILE` to use a different file. Restart the server after editing `.env`.

| Variable                                       | Default                                       | Purpose                                                                                                |
| ---------------------------------------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `DATABASE_URL`                                 | `sqlite:///./ar_engine.db`                    | Database location (relative to where uvicorn is started)                                               |
| `COPILOT_PROVIDER`                             | `mock`                                        | `mock` (offline templates), `gemini` (needs `GEMINI_API_KEY`) or `claude` (needs `ANTHROPIC_API_KEY`). |
| `COPILOT_MODEL`                                | `gemini-3.5-flash-lite` / `claude-opus-5-5`   | Model for the chosen provider.                                                                         |
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY`         | _(unset)_                                     | API key for the chosen provider. Keep it in `.env` only; never commit it.                              |
| `FX_PROVIDER`                                  | `mock`                                        | `mock` (fixed demo rates you can move) or `frankfurter` (live ECB reference rates, no key).            |
| `DISPATCH_PROVIDER` / `PO_EXTRACTION_PROVIDER` | `mock`                                        | Outbox that never emails / plain-text PO parser.                                                       |
| `PO_CONFIDENCE_THRESHOLD`                      | `0.8`                                         | Extractions below this are flagged `needs_review`                                                      |
| `CORS_ORIGINS`                                 | `http://localhost:5173,http://127.0.0.1:5173` | Browser origins allowed to call the API                                                                |
| `ENABLE_DEMO_ENDPOINTS`                        | `true`                                        | Turns on `/api/v1/demo/*` (outage simulation). Turn off outside local demos.                           |
| `DEMO_USER_PASSWORD`                           | `demo-password`                               | Password given to the demo users when first created. Local demos only.                                 |
| `SESSION_HOURS`                                | `8`                                           | How long a sign-in lasts                                                                               |

No real secrets are required, and `.env` files are git-ignored. The demo password is a local convenience: change it before showing the app to anyone, and never reuse a real password.

---

## API Overview

All routes are under `/api/v1` and, except login, require an `Authorization: Bearer <token>` header. **AM** = Account Manager only, **CFO** = CFO only, otherwise any signed-in user. Full schemas are in `/docs`.

| Method & path                                                                                   | Purpose                                                                       |
| ----------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `POST /auth/login` · `POST /auth/logout` · `GET /auth/me`                                       | Sign in (returns a token), sign out, current user                             |
| `POST /invoices` (AM)                                                                           | Create a draft invoice (PO required)                                          |
| `GET /invoices` · `GET /invoices/{id}`                                                          | List (archived hidden unless `include_archived=true`) / fetch                 |
| `POST /invoices/{id}/issue` (AM)                                                                | Issue and lock the FX rate                                                    |
| `POST /invoices/{id}/pay` (AM)                                                                  | Record a full or partial payment                                              |
| `DELETE /invoices/{id}` (CFO)                                                                   | Soft delete (archive); paid invoices only                                     |
| `GET /invoices/{id}/fx-variance`                                                                | Unrealized FX gain/loss for one invoice                                       |
| `GET /fx/rate?base=USD&quote=CAD`                                                               | Current cached rate and `is_stale` flag                                       |
| `POST /documents/extract-po` (AM)                                                               | Suggest invoice fields from PO text (`content_text` or `content_base64`)      |
| `POST /aging/run` (AM)                                                                          | Evaluate aging stages (optional `as_of_date` to simulate any day)             |
| `GET /workbench/drafts?draft_status=pending_review`                                             | Review queue                                                                  |
| `POST /workbench/approve-draft` (AM)                                                            | Approve (optionally with edits or an override reason) and queue in the outbox |
| `POST /workbench/reject-draft` (AM)                                                             | Reject with a required reason                                                 |
| `GET /outbox`                                                                                   | Notices queued after approval                                                 |
| `GET /metrics/monthly-owed` · `GET /metrics/monthly-owed/invoices` · `GET /metrics/fx-exposure` | Owed this month, its drill-down list, FX Exposure                             |
| `GET /audit-logs`                                                                               | Read-only audit trail                                                         |
| `POST /demo/fx-outage` · `/demo/fx-rate` · `/demo/copilot-outage`                               | Demo-only fault and market simulation                                         |

---

## Demo Walkthrough

With the seed data loaded and both servers running, open <http://localhost:5173>.

**Normal path** (signed in as `account.manager`)

1. **Dashboard:** "Total Invoices Owed" for this month; click it to drill down to the invoices behind the number (FR-04).
2. **Demo Controls → Run aging** for today: 6 drafts, one per stage. Run it again: 0 new, 6 skipped (FR-01).
3. **Review Workbench:** open a draft, edit the message, then **Approve & queue**. The confirmation shows the outbox message number (NFR-01).
4. **Outbox & Audit:** the queued notice contains your edits. The audit log shows the approval with old and new text, your username and the hash (NFR-02).
5. **Invoices → New invoice → Use sample → Extract fields:** the PO fields fill in with a confidence score. Create the invoice, then **Issue** it to lock the rate (FR-02, FR-03, FR-06).

**Role check:** sign out, then sign in as `cfo`. The CFO can read everything and archive a _paid_ invoice, but sees no create, issue or approve buttons, and the API returns 403 if called directly.

**Exception paths** (UI or `/docs`)

| Try this                                                                     | Expected result                                                                  |
| ---------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| Approve the same draft again                                                 | `409` already approved                                                           |
| Pay an invoice, then approve its draft                                       | `409` paid (an override reason can't bypass this)                                |
| Make a partial payment, then approve its draft                               | `409` invoice changed after the draft; the workbench asks for an override reason |
| ...then approve with `override_reason: "string"`                             | `422`: placeholder reasons are refused                                           |
| ...then approve with a real reason (10+ characters)                          | `200`, with the reason in the audit log                                          |
| `POST /invoices` with `po_number: "  "`                                      | `422`                                                                            |
| `POST /demo/fx-rate` (USD→CAD 1.50), then `GET /invoices/{id}`               | Locked rate unchanged; `/fx-variance` shows the gain/loss                        |
| `POST /demo/fx-outage {"enabled": true}`, then `GET /fx/rate`                | Last rate returned with `is_stale: true`                                         |
| `POST /demo/copilot-outage {"enabled": true}`, then run aging on a new stage | `generation_failures: 1`; nothing claimed; succeeds after recovery               |
| CFO tries to approve a draft, or Account Manager tries to archive            | `403` with the role required                                                     |
| Any API call without signing in                                              | `401`                                                                            |

---

## Running Tests

From the repository root, with the virtual environment active:

```bash
pytest
```

Each test runs against a fresh in-memory SQLite database, so tests never touch `ar_engine.db` or depend on each other.

| File                                                     | Covers                                                                                                                                                                                                                                                   |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_aging_stages.py`                                   | FR-01: all six stage offsets, between-stage days, reruns, progression, skipped states, a concurrent-claim race, copilot outage (NFR-05)                                                                                                                  |
| `test_workbench.py`                                      | NFR-01: no dispatch before approval, edits, double approval, paid/stale/archived guards, placeholder overrides, reject flow                                                                                                                              |
| `test_fx.py`                                             | FR-02 / NFR-05: rate lock under market moves, cache TTL, variance math, exposure, stale fallback, 503, unsupported pair                                                                                                                                  |
| `test_po_extraction.py`                                  | FR-03 / FR-06: full and partial extraction, review flag, base64, binary input, size limit, provenance hash                                                                                                                                               |
| `test_records_and_audit.py`                              | FR-04 / FR-05 / NFR-02: month-filtered owed total and drill-down, archive only when paid, audit coverage and hash integrity, read-only audit API, seed script                                                                                            |
| `test_auth.py`                                           | NFR-01 / NFR-04: every route requires sign-in, login/logout, bad and expired tokens, hashed storage, actor taken from the session, role separation                                                                                                       |
| `test_config.py`                                         | `.env` loading, precedence over the file, and that `.env.example` documents every setting                                                                                                                                                                |
| `test_real_adapters.py`                                  | FR-06 / FR-02 / NFR-05: Gemini and Claude drafts (facts filled by code, schema and effort sent, refusal/error/malformed handling, outage retry) and Frankfurter rates (parsing, unknown currency, outage, stale fallback), all offline with fake clients |
| `test_invoices_and_fx.py`, `test_aging_and_workbench.py` | Original smoke tests                                                                                                                                                                                                                                     |

Current result: **102 passed** (no test calls the network: Gemini, Claude and Frankfurter get fake clients).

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

POST /api/v1/workbench/approve-draft {"draft_id": 1}   (signed in as account.manager)  -> 200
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
| 7   | Any caller could approve as anyone by typing an `actor_id`                                                       | Comparing the code against NFR-01 ("authenticated" approval)            | Sign-in with roles; the actor always comes from the session                                                  |
| 8   | Timestamps showed UTC as local time ("Dec 2, 3:18 AM" for an evening action)                                     | Browser walkthrough of the new frontend                                 | SQLite drops the timezone; it is now re-attached as UTC when rows load                                       |

Further evidence, false-positive/negative analysis and remaining risks are in [`model_card.md`](model_card.md).

---

## Limitations & Risks

**Not implemented / differs from the design report**

- **Demo-grade sign-in (NFR-04 partial).** Two seeded users with a shared demo password; no sign-up, password reset, MFA or login rate limiting. Data is not encrypted at rest and there is no TLS in local runs. A production version would use the client's SSO and HTTPS behind the same role checks.
- **No scheduler (FR-01).** The report specifies an hourly cron; the prototype runs aging when triggered (`POST /aging/run`), which also makes any date reproducible for demos.
- **Live providers are opt-in.** By default rates are fixed demo values and drafts come from templates; the LLM copilot and Frankfurter are switched on in `.env`. Frankfurter publishes ECB reference rates once per working day, not intraday quotes, and the moving-rate demo control only works with the fixed demo rates.
- **LLM drafts need a network round trip.** An aging run drafts invoices one after another, so a large run is slow; failures are logged and retried on the next run. Only stage, tone and customer ID are sent to the API, never amounts or names.
- **PO extraction reads plain text only** (no PDF/OCR), and **the outbox never sends email**; both are deliberate for the prototype.
- **FR-04** follows the report's SQL, so invoices overdue from _earlier_ months are not in the monthly total; they show in the aging queue and FX Exposure instead. Drafts (never issued) are excluded, a small tightening of the report's query.
- **FR-05** retention (7 years) is not enforced, and there is no way to void a mistaken _draft_ invoice, since archiving requires a zero balance.
- **FR-03** PDF rendering of the PO is not implemented. **NFR-06** is partly covered (labelled controls, visible keyboard focus, print styles) but has not been audited against WCAG 2.1 AA.
- **NFR-03** (≤400 ms at 30,000 rows) has not been load-tested.
- **Not audit-proof.** Audit hashes prove a row matches its content, but rows aren't chained, so a database administrator could delete a row without detection.
- **Single process only.** The in-memory FX cache and per-invoice locks assume one server process; the database constraint is the guard across processes.

**Risks**

- A stale FX rate may be locked onto an invoice during an outage. It is flagged (`fx_locked_from_stale`) but not blocked.
- Template drafts can't judge customer relationship context, so a reviewer must still read every draft.

---

## Use of AI Assistance

Generative AI (Claude Code) was used as a development assistant: proposing the action plan, adapters, tests and documentation, and diagnosing defects. Every change was reviewed, run against the test suite and exercised in Swagger or the browser before being committed. Notable AI-assisted outputs that were revised or rejected, and how they were validated, are recorded in [`model_card.md`](model_card.md#7-ai-assistance-log). At runtime, Gemini or Claude drafts reminder text when `COPILOT_PROVIDER` is `gemini` or `claude`; every draft stays `pending_review` until a person approves it.

---

## Reflection

Building the prototype showed that the hard part of "AI-assisted" AR is not generating text but **deciding when generated text is allowed to leave the building**. Most of the defects found were in guardrails that _looked_ correct in manual testing. Defect 2 is the clearest case: a default value in the testing tool silently satisfied a safety check, and only automated tests with deliberate failure cases exposed it. Keeping the stage logic, rate locking and approval rules deterministic made them testable and kept the AI component replaceable.

The main fairness and harm risks are in _who_ receives escalating reminders and _how_ they are worded. A rigid stage schedule treats a long-standing customer with a one-day delay the same as a chronic late payer, and automated firm language can damage relationships. That is why the design keeps a person responsible for every outbound message, records their edits and overrides, and makes the copilot easy to swap or disable. See the [model card](model_card.md) for the full analysis.

---

## Contributing & License

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to run the checks and the ground rules that protect the human-approval, FX-lock and audit guarantees. Released under the [MIT License](LICENSE).
