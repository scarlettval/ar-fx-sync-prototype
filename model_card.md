# Model & System Card: Cribo

**Status:** Working end-to-end prototype (FastAPI + React) with role-based sign-in and 102 passing automated tests.
**Repository:** <https://github.com/scarlettval/ar-fx-sync-prototype>
**Demo / Run Path:** Local FastAPI + SQLite + React. From `backend/`, run `python seed_demo.py --reset`, then `python -m uvicorn main:app --reload`. From `frontend/`, run `npm install` then `npm run dev`, and open <http://localhost:5173>. Full setup and demo users are in the [README](README.md#getting-started).
**Last updated:** 2026-12-01

---

## 1) What Is This System?

- **Name:** Cribo (AR & FX synchronization engine; demo company: the fictional Equipment Inc.)
- **Purpose:** Synchronize Accounts Receivable (AR) aging stages, post-issue foreign-exchange (FX) rate locking, human-in-the-loop reminder review, and append-only audit logging, so that a distributor's cross-border invoices are followed up consistently, priced at a frozen rate, and never chased without a person's approval.
- **Components:** FastAPI service layer (`main.py`, `schemas.py`), SQLAlchemy/SQLite persistence (`models.py`, `database.py`), domain services (`aging_service.py`, `fx_service.py`, `audit.py`), and four swappable adapters with offline defaults: `copilot.py` (draft text: Gemini, Claude or templates), `dispatch.py` (outbox), `po_extraction.py` (PO parsing) and the FX provider in `fx_service.py` (Frankfurter/ECB or fixed demo rates).

### Problem Reality & Intended Stakeholders

- **Real workflow & pain points:** The client, a regional industrial and trade-supply distributor, tracks invoices in spreadsheets, converts CAD/EUR prices by hand from public websites, and sends payment reminders from personal inboxes. Over a 12-month discovery window (1,420 invoices) the average DSO reached 52.4 days on Net-30 terms. 28% of open invoices were more than 45 days overdue, spot-rate drift reduced margin on sampled FX lines by about 2.8%, and 18% of invoices sent to contractor AP portals were rejected for missing or malformed PO numbers.
- **Stakeholders:**
  - The **Account Manager** enters invoices and reviews, edits, approves or rejects every reminder.
  - The **client AP specialist** supplies purchase orders and receives reminders.
  - The **CFO / Controller** monitors owed and FX-exposure metrics and owns archival and override policy.
  - **Course reviewers** evaluate the engineering.
- **Stakeholder discovery:** Requirements come from discovery consultations with the client's Operations Lead, plus a 4-week time-motion sample with Account Managers (August–September 2026). Both are documented in the Assignment 2 Solution Design Report under an NDA; identifying details are redacted. The engagement is a real commercial project awaiting scope approval.

### Why This Approach (Originality & Scope)

- Instead of a generic CRUD app or an unguarded AI emailer, the prototype pairs **deterministic financial rules** with an **assistive draft workflow** in which humans keep approval authority. The deterministic rules are:
  - post-issue FX locking
  - a mandatory PO number
  - `UNIQUE(invoice_id, aging_stage)` deduplication
  - `409 Conflict` guards on paid, stale or archived drafts
  - placeholder-proof override reasons
  - soft deletion
- **Planned vs. implemented scope:**

| Area          | Planned (Assignments 1–2)                                    | Implemented                                                                                                                                                                                 |
| ------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Platform      | Add-on to the client's on-premises Laravel ERP, MySQL, Redis | FastAPI + SQLite + in-memory cache, so a reviewer can run it in minutes with no infrastructure. Domain model and API contracts preserved.                                                   |
| Scheduling    | Hourly cron                                                  | On-demand `POST /aging/run` with an `as_of_date` for reproducible demos                                                                                                                     |
| Draft copilot | Local or cloud LLM, tone-adjusted by payment history         | An LLM (`GeminiDraftCopilotService` or `ClaudeDraftCopilotService`) writes the subject and opening in the stage's tone; code fills in every figure. Template adapter is the offline default |
| PO extraction | OCR / LLM over PDF attachments                               | Regex over plain-text POs behind `PoExtractionAdapter`, with a confidence gate                                                                                                              |
| Dispatch      | SMTP after approval                                          | Mock outbox table; nothing is sent                                                                                                                                                          |
| Security      | SSO, RBAC, AES-256 at rest, TLS 1.3                          | Demo sign-in with two roles (Account Manager, CFO), scrypt-hashed passwords and expiring tokens; actor taken from the session. No SSO, encryption at rest or TLS (see §6).                  |
| UI            | Workbench, invoice form, CFO dashboard                       | React (Vite + Tailwind): dashboard with drill-down, invoice form with PO extraction and FX preview, review workbench, outbox & audit view, demo controls                                    |

---

## 2) How Does It Work?

- **Plan & model:**
  - Invoices store `po_number` (non-empty `CHECK` constraint), currencies, `exchange_rate_locked`, `fx_locked_from_stale`, `subtotal_base`, `total_foreign`, `balance_due`, dates, status and `archived_at`.
  - Candidate drafts store an `invoice_snapshot_updated_at` timestamp.
  - `notification_dispatches` records one claim per `(invoice, stage)` under a `UNIQUE` constraint.
  - `outbox_messages` holds approved notices.
  - `audit_logs` records the actor, old and new values, and a SHA-256 hash.
- **Analyze:**
  - **FX:** `FxService` caches each currency pair for 60 minutes. On issue, `lock_rate_on_issue` freezes the rate and the foreign total. `calculate_unrealized_variance` converts the outstanding foreign amount back at today's rate to report gain or loss, without changing the invoice. If the provider fails, the last cached rate is returned and flagged stale. With no cached rate, the API returns `503`.
  - **Aging:** `aging_service.py` evaluates issued, unpaid, non-archived invoices against exact day offsets: due in 7 days → `-7d`, due today → `due`, 1/7/14/30 days overdue → `+1d`, `+7d`, `+14d`, `+30d`. "Today" is the local business day unless `as_of_date` is given.
  - **AI / LLM assistance at runtime:** With `COPILOT_PROVIDER=gemini` (default model `gemini-3.5-flash-lite`) or `claude` (default `claude-opus-5-5`, low effort), the model returns schema-constrained JSON and writes each draft's subject line and opening paragraph. The request carries only the stage, the tone and the customer ID; invoice number, PO, due date and balance are added by code afterwards. A refusal, error, cut-off or malformed answer raises `CopilotUnavailableError`, which the aging run logs and retries. Every draft is inert (`pending_review`) until a person approves it. The template adapter remains the offline default and is what the test suite uses. GenAI was also used during development (see §7).
- **Act:**
  - For each eligible invoice, the aging engine asks the copilot for a draft, then saves the draft and the stage claim inside a per-invoice savepoint. If the copilot fails, the invoice is skipped, the failure is logged, and the stage stays unclaimed so the next run retries it.
  - Approval is the only path to the outbox. It checks, in order: the draft is still pending, the invoice is not archived, it is not paid, and it has not changed since the draft was created. The last check can be overridden with a real reason; the paid check cannot.
  - Reviewer edits are applied, and the original and final text are both kept in the audit log.
- **Test & reflect:**
  - Development started with manual Swagger checks on `INV-1001` (USD→CAD, $1,000.00, due 2026-12-08). Those runs appeared to work: `-7d` draft created, second approval returned `409`.
  - Automated tests later showed the first approval only succeeded because Swagger's default `"override_reason": "string"` bypassed the stale check. Every new draft was in fact stale.
  - That defect and seven others (listed in §5) were fixed. The suite now has **102 passing tests** grouped by requirement, including 28 for the Gemini, Claude and Frankfurter adapters (run offline with fake clients).

---

## 3) Inputs and Outputs

### Inputs

- **Representative scenarios and payloads:**
  - Create invoice (`POST /api/v1/invoices`): `{"invoice_number": "INV-1082", "customer_id": 42, "po_number": "PO-8841", "base_currency": "USD", "foreign_currency": "CAD", "subtotal_base": 12450.00, "issue_date": "2026-11-01", "due_date": "2026-11-24"}`, plus an optional `po_source_hash`. Every request carries the signed-in user's bearer token; the audit actor comes from it.
  - Issue (`POST /invoices/{id}/issue`) locks USD/CAD at 1.36, giving `total_foreign: 16932.0`.
  - Run aging (`POST /aging/run`): `{"as_of_date": "2026-12-01"}`.
  - Approve (`POST /workbench/approve-draft`): `{"draft_id": 1, "edited_body": "...", "override_reason": "Customer called; balance confirmed unchanged."}` (Account Manager only).
  - Reject (`POST /workbench/reject-draft`): `{"draft_id": 1, "reason": "Customer already sent remittance advice."}`.
  - Record payment (`POST /invoices/{id}/pay`): `{"amount": 400.00}`.
  - Soft delete: `DELETE /invoices/{id}` (CFO only, fully paid invoices only).
  - Sign in: `POST /auth/login` with `{"username": "account.manager", "password": "..."}` returns a bearer token.
  - Extract PO (`POST /documents/extract-po`): `{"filename": "po.txt", "content_text": "PO Number: PO-2026-0420\nCustomer ID: 314\n..."}` or `content_base64`.
  - Metrics and audit: `GET /metrics/monthly-owed?as_of=2026-12-01`, its drill-down `GET /metrics/monthly-owed/invoices`, `GET /metrics/fx-exposure`, `GET /audit-logs?limit=100`.
- **Input shapes and edge cases tested:**
  - **Invoices:** blank or whitespace PO (`422`), duplicate `invoice_number` (`409`), due date before issue date (`422`), unsupported currency pair (`400`).
  - **Aging:** every stage offset plus the days between stages (no draft), paid, archived and unissued invoices (skipped), and partial payments (still aged, showing the remaining balance).
  - **FX outages:** provider down with a cached rate (stale fallback) and without one (`503`).
  - **PO extraction:** complete, partial and PO-less documents; binary (PDF-like) content; invalid base64; empty and over-1 MB documents.
  - **Overrides:** placeholder override reasons (`"string"`, `"ok"`, whitespace, under 10 characters → `422`).

### Outputs & Evidence

- **Detected conditions and guardrail triggers (observed):**
  - `201` on create (`status: "draft"`, no locked rate); `200` on issue with `exchange_rate_locked: 1.36`.
  - First aging run: `drafts_created: 1`. Same-day rerun: `drafts_created: 0`, `duplicates_skipped: 1`.
  - `409` on duplicate invoice number, re-approval, and approval of a paid, archived or changed invoice without a real override.
  - `422` on placeholder override reasons and blank POs.
  - `503` from `/fx/rate` and `/issue` when the provider is down with an empty cache. The invoice remains `draft`.
  - Archiving an invoice with any balance (unpaid, partially paid, or never issued) returns `409` and writes no audit event. Archiving a paid invoice sets `archived_at`; it disappears from `GET /invoices` but remains with `include_archived=true` and in the audit log.
  - Monthly owed for December 2026 counts only open, issued invoices due Dec 1–31. Invoices due Nov 30 or Jan 1, paid and draft invoices are excluded, and the drill-down list sums to the same total.
  - Copilot outage: `generation_failures: 1` and a `CANDIDATE_DRAFT_FAILED` audit event. The next run creates the draft.
- **Generated artifacts:**
  - Candidate drafts, for example `+7d` / `firm_followup`: _"Past Due Notice (7 Days): INV-1082 (PO #PO-8841)"_, balance `16932.00 CAD`.
  - Outbox messages, created only on approval.
  - Locked FX fields.
  - FX variance: USD/CAD moving from 1.36 to 1.38 gives `unrealized_gain_loss_base: -180.43` on $12,450.
  - Monthly owed and FX-exposure metrics.
  - Audit rows with SHA-256 hashes.
- **Validation summary:**
  - `pytest` → **102 passed**. See the [README test table](README.md#running-tests) for the requirement mapping.
  - Seed script + aging run on today's date → exactly 6 drafts, one per stage. Paid, archived, unissued and between-stage invoices are skipped.
  - `ar_engine.db` and `.env` are git-ignored.

---

## 4) Reliability, Safety, and Governance Rules

### Rule 1 — Approval guardrails: paid, archived, changed, already decided (`POST /api/v1/workbench/approve-draft`)

- **What the rule checks:** The draft must still be `pending_review`, and the invoice must not be archived and must have a positive balance. These cannot be overridden. If the invoice's `updated_at` is later than the draft's `invoice_snapshot_updated_at`, approval returns `409` unless `override_reason` contains a real explanation: at least 10 characters and not a known placeholder such as `"string"`.
- **Why it matters:** It prevents an Account Manager from sending a reminder for an invoice that was just paid, archived, or changed under a pending draft. It also makes the human decision deliberate and recorded.
- **Potential false positive:** Any change to the invoice marks pending drafts stale, including harmless ones. For example, a later aging run for a _different_ stage, or a small partial payment that the reviewer is happy to ignore. The reviewer then has to type an override reason for a draft that is still accurate.
- **Potential false negative:** An override reason only has to _look_ real. `"approved by me ok"` passes the length and placeholder checks. A stale draft approved with an override still shows the old balance unless the reviewer edits it. Approvers are now verified by sign-in, but the two demo accounts share one password, so anyone who knows it can act as either role.

### Rule 2 — Post-issue FX rate lock and stale-cache fallback (`fx_service.py`, `POST /invoices/{id}/issue`)

- **What the rule checks:** On issue, the current cached rate (60-minute TTL) is written to `exchange_rate_locked` and `total_foreign`, and is never recalculated. If the provider fails, the last cached rate is used and the invoice is marked `fx_locked_from_stale = true`. With no cached rate, issue fails with `503` and the invoice stays `draft`. Unsupported pairs return `400`.
- **Why it matters:** The customer is billed a fixed foreign amount that cannot drift after issue. A provider outage never blocks invoicing if a recent rate exists, and never invents a rate if one doesn't.
- **Potential false positive:** An issue attempt fails with `503` during a short outage right after a server restart (empty cache), even though a rate from a few minutes earlier would have been acceptable to the business.
- **Potential false negative:** During a long outage, a rate cached hours or days earlier is still used and locked permanently. It is flagged but not blocked, and there is no maximum staleness age. In a volatile market this can under-bill the customer.

### Rule 3 — Stage deduplication: `UNIQUE("invoice_id", "aging_stage")` plus per-invoice lock (`aging_service.py`)

- **What the rule checks:** Each open invoice is evaluated against exact day offsets. A stage is claimed by inserting a `notification_dispatches` row inside a savepoint; the database constraint rejects a second claim even if two runs race. A per-invoice lock serializes work within one process.
- **Why it matters:** Re-running `/aging/run`, or two overlapping runs, never produces duplicate drafts or duplicate customer reminders, and one conflict doesn't undo other invoices' drafts.
- **Potential false positive:** If a due date is corrected after a stage fired, the invoice can't receive a corrected reminder for that same stage. Likewise, a reviewer who rejects a draft by mistake cannot regenerate it for that stage, because the claim is permanent.
- **Potential false negative:** Stages fire on _exact_ offsets. If no run happens on the exact day (server down, missed trigger), that stage is skipped permanently rather than caught up. The in-memory lock only covers a single process; across processes, the database constraint is the only protection.

### Rule 4 — PO extraction confidence gate (`POST /api/v1/documents/extract-po`)

- **What the rule checks:** The extractor scores each field it finds. `po_number` is weighted highest at 35%. A document is flagged `needs_review` if total confidence is below `PO_CONFIDENCE_THRESHOLD` (default 0.8) or no PO number is found. Extraction never creates an invoice. It returns a SHA-256 `source_hash` that can be linked to the invoice the clerk submits.
- **Why it matters:** It addresses the 18% portal-rejection rate by pre-filling PO data, while keeping a person responsible for what goes onto the invoice.
- **Potential false positive:** A valid PO that labels fields differently (e.g. "Order Ref" instead of "PO Number") scores low and is flagged, even though every value is present.
- **Potential false negative:** The regex takes the _first_ match. A document mentioning an old PO number in a note before the real header would extract the wrong PO with full confidence and not be flagged.

### Rule 5 — Copilot failure isolation (`aging_service.py`, NFR-05)

- **What the rule checks:** If draft generation raises an error for an invoice, no draft or stage claim is written, a `CANDIDATE_DRAFT_FAILED` audit event is recorded, and the run continues with the other invoices.
- **Why it matters:** One failing invoice, or an LLM outage, cannot block reminders for every other invoice, and the failed stage is retried on the next run.
- **Potential false positive:** A permanent, data-specific failure (e.g. an invoice the copilot can never format) is retried and logged on every run.
- **Potential false negative:** If the outage lasts past the stage's exact day, the retry never matches that stage again (see Rule 3), so the reminder is silently missed apart from the audit event.

### Rule 6 — Archive only settled invoices (`DELETE /api/v1/invoices/{id}`, FR-05)

- **What the rule checks:** An invoice can be archived only when `balance_due` is 0. Otherwise the API returns `409` with the outstanding amount. Archiving sets `archived_at`, keeps the row for retention, and records the actor in the audit log.
- **Why it matters:** Open receivables can't disappear from the aging engine, the dashboard or FX Exposure, whether by mistake or to make the numbers look better.
- **Potential false positive:** A genuinely uncollectible invoice (bad debt) or a draft created by mistake can't be archived, because both still carry a balance. A separate write-off or void action, approved by the CFO, would be needed.
- **Potential false negative:** A payment recorded in error (e.g. an inflated amount by the Account Manager) makes the invoice look settled, and the CFO could then archive it; nothing cross-checks payments against bank records.

### Rule 7 — Signed-in, role-checked actions (`auth.py`, NFR-01 / NFR-04)

- **What the rule checks:** Every API route except login and health requires a valid, unexpired bearer token (401 otherwise). Creating, issuing, paying, aging, PO extraction and draft approval/rejection require the Account Manager role. Archiving requires the CFO role (403 otherwise). The audit `actor_id` is always the signed-in username; any `actor_id` in the request body is ignored.
- **Why it matters:** NFR-01 requires _authenticated_ approval. Without it, the audit log could only show who _claimed_ to approve a reminder.
- **Potential false positive:** A session expiring mid-review (default 8 hours) sends the reviewer back to sign-in and loses unsaved draft edits.
- **Potential false negative:** The shared demo password means sign-in proves knowledge of the password, not identity. Tokens aren't bound to a device, so a copied token works until it expires or the user signs out.

---

## 5) Evaluation & Evidence

| Evidence                   | Result                                                                                                                                                                                                                                         |
| -------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Automated tests (`pytest`) | 102 passed. Each requirement has normal and failure cases (see README test table).                                                                                                                                                             |
| Concurrency                | Simulated race: a parallel claim between check and insert rolls back only the affected invoice                                                                                                                                                 |
| Seed + aging smoke test    | 10 seeded invoices → 7 evaluated → 6 drafts, one per stage                                                                                                                                                                                     |
| Browser walkthrough        | Sign-in → dashboard (owed $2,510.50, matching seed data) → aging run (6 drafts, rerun 0 new / 6 skipped) → edit and approve (outbox #1) → partial payment → stale-draft override prompt → CFO archives a paid invoice, has no approve controls |
| Manual Swagger runs        | Create → issue → aging → approve → re-approve (409) on `INV-1001`; repeated after fixes                                                                                                                                                        |

**Defects found during validation and fixed**

1. The aging run made its own drafts stale, so the first approval returned 409.
2. Swagger's default override reason `"string"` bypassed the stale guard. This hid defect 1 during manual testing.
3. A duplicate-stage error rolled back every earlier draft in the same run.
4. "Today" was calculated in UTC, so evening runs evaluated the next day. This is why an early manual run showed `as_of_date` defaulting to `2026-12-02`.
5. Reminders quoted the full invoice total after a partial payment.
6. The test harness was malformed and shared the real database file.
7. Anyone could approve as anyone by sending an `actor_id`; fixed with sign-in and role checks.
8. Timestamps came back without a timezone (SQLite drops it), so the browser showed UTC as local time. Found in the browser walkthrough; fixed by re-attaching UTC on load, with a regression test.

---

## 6) Limitations, Risks & Ethical Considerations

- **Sign-in is demo-grade.** Two seeded accounts share the `DEMO_USER_PASSWORD`; there is no sign-up, password reset, MFA, account lockout or login rate limiting. The token is kept in the browser's sessionStorage, which a cross-site-scripting bug could read. NFR-04's AES-256 at rest and TLS 1.3 are not implemented locally. Production would use the client's SSO behind the same role checks.
- **Audit integrity is per-row.** Each hash matches its row's content, but rows aren't chained, so a deleted row is undetectable.
- **Requirement gaps:**
  - **FR-01:** no hourly scheduler.
  - **FR-04:** by design (matching the report's SQL), invoices overdue from earlier months are not in the monthly total.
  - **FR-05:** 7-year retention isn't enforced, and a mistaken draft invoice can't be voided.
  - **FR-03 / NFR-06:** no PDF rendering.
  - **NFR-03:** latency not load-tested.
- **Live providers are opt-in.** LLM drafts and Frankfurter rates are switched on in `.env`; the defaults are templates and fixed demo rates. Frankfurter rates are daily ECB reference rates. PO parsing is plain-text only. Nothing is emailed.
- **LLM wording risk.** The model may phrase a reminder too softly or too firmly for a given customer. The stage fixes the tone, the prompt forbids threats, fees and invented facts, and a person reviews every draft, but wording quality has only been checked by hand, not with a formal evaluation set.
- **Fairness and harm:** The fixed stage schedule escalates tone purely on days overdue. A long-standing customer one day late gets the same `+1d` message as a habitual late payer, and the `+30d` "final escalation" text could harm relationships or reach a customer with a legitimate dispute. These are reasons the design keeps a person responsible for every message and logs edits and overrides. A future LLM copilot that adjusts tone from payment history could add bias (for example, harsher tone toward smaller or foreign customers). It would need evaluation across customer segments before use.
- **Privacy:** Only synthetic demo data is in the repository. Real customer names, contacts and banking details must never be committed; `.env` and `*.db` files are git-ignored.

---

## 7) AI Assistance Log

GenAI (Claude Code) was used as a development assistant. The developer reviewed every output, ran the test suite, and checked behavior in Swagger before committing. The model is not used at runtime.

| Area                                         | What AI proposed                                                   | Outcome / validation                                                                                                                   |
| -------------------------------------------- | ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| Architecture and UML diagrams                | Initial `architecture.mmd` / `uml.mmd` layouts                     | Used as a guide; tone enum and `modified` draft status deliberately not adopted (approved drafts record `was_edited` instead)          |
| Action plan                                  | Phased plan from diagrams and requirements                         | Adopted; tracked against FR/NFR IDs                                                                                                    |
| Test harness                                 | Isolated in-memory database fixture                                | Adopted after confirming no `.db` file is created and tests pass in any order                                                          |
| Root cause of 409 on first approval          | Snapshot taken before the run updated `updated_at`                 | Confirmed by reproducing the failure, fixed, regression-tested                                                                         |
| Adapters, FX variance, PO extraction, outbox | Interfaces, mock implementations and endpoints                     | Reviewed for fit with the design report; gain/loss sign convention checked by hand against Scenario B; 50 tests added                  |
| PO upload format                             | Multipart file upload                                              | **Revised** to JSON (`content_text` / `content_base64`) to avoid adding a dependency                                                   |
| Seed-script verification                     | Re-seed and re-run aging in one command                            | **Blocked** by a safety check: it would have run `--reset` against the real `ar_engine.db`. Re-done against a temporary database only. |
| Login (option B)                             | Small token sign-in with two roles, designed to be replaced by SSO | Adopted after weighing it against documenting the gap or building full production auth; 13 tests added                                 |
| React frontend                               | Pages, components, API client                                      | Walked through in the browser; two bugs found and fixed (UTC timestamps, cramped table layout)                                         |
| README and this card                         | Drafted from code, test output and the design report               | Sample outputs captured from a real run, not invented; requirement gaps checked against the report                                     |
