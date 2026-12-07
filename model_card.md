# Model & System Card: Cribo

**Status:** Working end-to-end prototype (FastAPI + React) with role-based sign-in and 102 passing automated tests.  
**Repository:** <https://github.com/scarlettval/ar-fx-sync-prototype>  
**Last updated:** 2026-12-01

---

## 1. Overview & Scope

- **Purpose:** Synchronize Accounts Receivable (AR) aging stages, post-issue foreign-exchange (FX) rate locking, human-in-the-loop reminder review, and append-only audit logging for cross-border invoices (demo company: Equipment Inc.).
- **Core architecture:**
  - **API & persistence:** FastAPI (`main.py`, `schemas.py`) + SQLAlchemy/SQLite (`models.py`, `database.py`).
  - **Domain services:** `aging_service.py`, `fx_service.py`, `audit.py`.
  - **Swappable adapters (offline defaults):** `copilot.py` (draft text: templates, Gemini, or Claude), `dispatch.py` (mock outbox), `po_extraction.py` (plain-text parser), and FX provider in `fx_service.py` (fixed demo rates or Frankfurter/ECB).
- **Problem & stakeholders:** Discovery with the client's Operations Lead and a 4-week Account Manager time-motion sample (Aug–Sep 2026, documented under NDA in the Assignment 2 Solution Design Report) highlighted manual spreadsheet tracking, manual FX lookups, personal-inbox reminders, 52.4-day average DSO on Net-30 terms (1,420 invoices over 12 months), 28% of open invoices >45 days overdue, ~2.8% FX margin drift on sampled lines, and 18% PO-related portal rejections. Users include **Account Managers**, **CFO / Controller**, **client AP specialists**, and **course reviewers**.

### Planned vs. Implemented

| Area            | Planned (Assignments 1–2)                 | Implemented in Prototype                                                                                                 |
| --------------- | ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| Platform        | Laravel ERP add-on, MySQL, Redis          | FastAPI + SQLite + in-memory cache for easy local runs                                                                   |
| Scheduling      | Hourly cron                               | Manual `POST /aging/run` with optional `as_of_date`                                                                      |
| Draft copilot   | Local/cloud LLM with payment-history tone | Optional Gemini/Claude for subject + opening (code fills numbers/facts); offline templates by default                    |
| PO extraction   | PDF OCR / LLM                             | Regex over plain text (`content_text` / `content_base64`) with confidence score                                          |
| Dispatch        | SMTP after approval                       | Mock outbox table only (no emails sent)                                                                                  |
| Auth & security | SSO, RBAC, AES-256 at rest, TLS 1.3       | Demo sign-in (`account.manager`, `cfo`), scrypt passwords, expiring SHA-256-hashed tokens; no SSO/encryption-at-rest/TLS |
| UI              | Workbench, invoice form, CFO dashboard    | React (Vite + Tailwind): dashboard + drill-down, invoices + PO/FX preview, review workbench, outbox/audit, demo controls |

---

## 2. How It Works

- **Data model:**
  - `invoices`: required non-empty `po_number`, currencies, `exchange_rate_locked`, `fx_locked_from_stale`, `subtotal_base`, `total_foreign`, `balance_due`, dates, status, `archived_at`.
  - `candidate_drafts`: tracks `invoice_snapshot_updated_at` to detect invoice changes after draft creation.
  - `notification_dispatches`: enforces one claim per `(invoice, stage)` via `UNIQUE(invoice_id, aging_stage)`.
  - `outbox_messages` & `audit_logs`: stores approved notices and SHA-256-hashed audit records with actor, old value, and new value.
- **Core workflows:**
  - **FX (`fx_service.py`):** Caches rates for 60 minutes; locks rate and `total_foreign` on issue without mutating locked values later. Computes unrealized gain/loss dynamically. Falls back to last cached rate (`fx_locked_from_stale = true`) on provider failure, or returns `503` if uncached (`400` for unsupported pairs).
  - **Aging (`aging_service.py`):** Evaluates issued, unpaid, non-archived invoices at exact offsets: `-7d`, `due`, `+1d`, `+7d`, `+14d`, `+30d` (using local business day unless `as_of_date` is passed). Writes draft + stage claim in a per-invoice savepoint; if copilot fails, skips invoice, logs `CANDIDATE_DRAFT_FAILED`, and leaves stage claimable for retry.
  - **Human review & approval:** Drafts start `pending_review` and cannot reach the outbox without an Account Manager approving them. Checks pending status, non-archived state, positive balance, and freshness (`updated_at` vs. snapshot) unless overridden with a valid reason. Both original and edited text are audited.
  - **Runtime LLM behavior:** When enabled (`COPILOT_PROVIDER=gemini` with `gemini-3.5-flash-lite` or `claude` with `claude-opus-5-5`, low effort), only stage, tone, and customer ID are sent; code injects invoice number, PO, due date, and balance. Refusals, errors, truncation, or malformed output raise `CopilotUnavailableError`. Tests use offline templates.

---

## 3. Inputs, Outputs & Edge Cases

- **Key endpoints & sample payloads:**
  - Auth & invoices: `POST /auth/login`, `POST /api/v1/invoices` (e.g., `INV-1082`, USD→CAD `12450.00`, `PO-8841`, optional `po_source_hash`), `POST /invoices/{id}/issue` (e.g., `1.36` → `16932.0` CAD), `POST /invoices/{id}/pay`, `DELETE /invoices/{id}` (CFO, paid only).
  - Aging & workbench: `POST /aging/run` (`{"as_of_date": "2026-12-01"}`), `POST /workbench/approve-draft`, `POST /workbench/reject-draft`.
  - Extraction & reporting: `POST /documents/extract-po`, `GET /metrics/monthly-owed`, `GET /metrics/monthly-owed/invoices`, `GET /metrics/fx-exposure`, `GET /audit-logs`.
- **Validated edge cases & responses:**
  - `422`: blank/whitespace PO, due date before issue date, empty/over-1 MB PO input, invalid override reasons (`"string"`, `"ok"`, whitespace, `<10` chars).
  - `409`: duplicate `invoice_number`, re-approval, approving paid/archived/changed invoices without a valid override, or archiving an invoice with `balance_due > 0`.
  - `400` / `503`: unsupported currency pair (`400`); FX outage with no cached rate (`503`).
  - `401` / `403`: missing/invalid/expired token (`401`); wrong role for action (`403`).
- **Sample outputs:** `201` on create, `200` on issue, idempotent reruns (`drafts_created: 0`, `duplicates_skipped: 1`), drafts such as `"Past Due Notice (7 Days): INV-1082 (PO #PO-8841)"`, FX variance examples (e.g., USD/CAD `1.36` → `1.38` giving `-180.43` base variance on `$12,450`), and `102 passed` in `pytest` (`ar_engine.db` and `.env` are git-ignored).

---

## 4. Safety & Governance Rules

| Rule                                               | Guardrail                                                                                                                             | False-Positive Risk                                                                | False-Negative Risk                                                                    |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| **1. Approval guards** (`approve-draft`)           | Requires `pending_review`, unpaid, non-archived, and fresh snapshot (or `>=10`-char non-placeholder `override_reason`)                | Benign updates (e.g., another stage run or small payment) can trigger stale check  | Plausible-looking override text can bypass staleness; demo accounts share one password |
| **2. FX lock & fallback** (`fx_service.py`)        | Locks rate on issue (60m cache); stale fallback if cached, `503` if empty cache, `400` if unsupported                                 | Cold-start outage with empty cache blocks issue even if recent rate was acceptable | Long outage can lock an old cached rate with no max-staleness cap                      |
| **3. Stage dedup** (`aging_service.py`)            | `UNIQUE(invoice_id, aging_stage)` + per-invoice lock inside savepoint                                                                 | Due-date fixes or accidental rejections cannot re-trigger the same stage           | Missed run on exact offset skips stage; in-process lock is single-process only         |
| **4. PO confidence gate** (`extract-po`)           | Scores extracted fields (`po_number` = 35%); flags `needs_review` below threshold (default `0.8`) or missing PO; returns SHA-256 hash | Non-standard labels (e.g., "Order Ref") may get flagged                            | First-match regex could grab an earlier note PO with high confidence                   |
| **5. Copilot isolation** (`aging_service.py`)      | Errors skip invoice, log `CANDIDATE_DRAFT_FAILED`, keep stage claimable, and continue batch                                           | Persistent bad input retries and logs on runs                                      | Outage past exact stage day misses that stage offset                                   |
| **6. Paid-only archive** (`DELETE /invoices/{id}`) | Archives only when `balance_due == 0` (`409` otherwise); sets `archived_at` and audits actor                                          | Uncollectible debts or mistaken drafts need a separate void/write-off flow         | Erroneous payment entry could let CFO archive without bank reconciliation              |
| **7. Auth & RBAC** (`auth.py`)                     | Bearer token required (except login/health); Account Manager vs. CFO roles; actor comes from session                                  | 8-hour token expiry mid-edit can interrupt work                                    | Shared demo password and unbound bearer tokens until logout/expiry                     |

---

## 5. Testing, Validation & Bugs Fixed

- **Evidence:** `102` passing `pytest` tests (including 28 offline adapter tests with fake clients), concurrency race simulation, seed + aging smoke test (10 seeded → 7 evaluated → 6 drafts), browser walkthrough, and manual Swagger checks.
- **8 bugs found and fixed during validation:**
  1. Aging runs made their own drafts look stale on first approval (`409`).
  2. Swagger default `"override_reason": "string"` masked defect #1 during manual testing.
  3. Duplicate-stage errors rolled back earlier drafts in the same batch.
  4. UTC "today" caused evening runs to evaluate the next day (e.g., `2026-12-02`).
  5. Reminders showed full invoice totals after partial payments.
  6. Test harness initially shared the real database file instead of isolating state.
  7. Request `actor_id` could spoof who performed actions prior to session-based auth/RBAC.
  8. SQLite stripped timezones, causing UTC timestamps to display as local time in the UI.

---

## 6. Limitations, Risks & Ethics

- **Auth & security:** Demo-only credentials (`DEMO_USER_PASSWORD`), no MFA/password reset/rate limiting, `sessionStorage` token storage, and no local AES-256 at rest or TLS 1.3 (SSO and production controls are planned for deployment).
- **Audit & scope gaps:** Audit hashes are per-row (not hash-chained against row deletion). Missing/deferred items include an hourly scheduler (FR-01), overdue carry-over in monthly owed (FR-04, intentional per spec), 7-year retention / draft voiding (FR-05), PDF rendering (FR-03/NFR-06), and load testing (NFR-03).
- **External providers & LLM risk:** Live LLM/Frankfurter integrations are opt-in; no real emails are sent; PO parsing is plain-text only. LLMs could introduce tone or phrasing issues, and automated tone scaling from payment history could risk customer-segment bias—requiring human review and evaluation before broader rollout.
- **Privacy:** Only synthetic demo data is included; `.env` and `*.db` are git-ignored.

---

## 7. AI Assistance Log

Used Claude Code during development with manual code review, test runs, and Swagger/browser checks; no LLM is required at runtime.

| Area                    | AI Proposal                            | Outcome & Validation                                                      |
| ----------------------- | -------------------------------------- | ------------------------------------------------------------------------- |
| Diagrams                | Initial `architecture.mmd` / `uml.mmd` | Adapted; skipped tone enum and `modified` status in favor of `was_edited` |
| Implementation plan     | Phased plan mapped to FR/NFR           | Adopted and tracked across milestones                                     |
| Test harness            | Isolated in-memory DB fixture          | Adopted after verifying clean order-independent runs and no stray `.db`   |
| Stale-draft `409` fix   | Snapshot/update ordering fix           | Reproduced, fixed, and regression-tested                                  |
| Adapters & FX/PO/outbox | Interfaces, mocks, endpoints           | Verified against design report and Scenario B math; 50 tests added        |
| PO upload endpoint      | Multipart upload                       | Changed to JSON (`content_text` / `content_base64`) to avoid extra deps   |
| Seed reset check        | Combined re-seed + aging command       | Blocked safety risk against live `ar_engine.db`; re-run on temp DB only   |
| Auth (Option B)         | Lightweight token auth + 2 roles       | Adopted as interim step before SSO; 13 tests added                        |
| React UI                | Frontend pages & client                | Verified in browser; fixed UTC timestamp display and table spacing        |
| README & model card     | Initial draft from code/tests/report   | Grounded in real outputs and verified against requirements                |
