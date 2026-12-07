<p align="center">
  <img src="frontend/public/cribo-logo.png" alt="Cribo logo" width="96">
</p>

# Cribo

**Cribo helps a distributor manage invoice follow-ups and foreign-exchange rates in one place.** It tracks when invoices need attention, prepares reminder drafts, and keeps a person in control of every customer communication. Exchange rates are recorded when an invoice is issued, and important actions are kept in an audit history.

**Course:** CEN 5035 Software Engineering — Final Project  
**Author:** Scarlett Valencia Pulido

<p align="center">
  <img src="assets/GIF.gif" alt="Cribo demo" width="800">
</p>

## Solution architecture

The diagram below shows how the app's interface, invoice workflows, approval process, and records work together.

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

For more detail, see the [architecture diagram](diagrams/architecture.mmd), [domain entities & state model UML diagram](diagrams/domain_entities_and_state_model_uml.mmd), and [services, workflow & pluggable adapters UML](diagrams/services_workflow_and_pluggable_adapters_uml.mmd).

## How it works

A typical invoice follow-up looks like this:

1. **Track invoices.** The app checks open invoices against six reminder points: seven days before the due date, on the due date, and 1, 7, 14, and 30 days after it.
2. **Prepare a reminder.** When an invoice reaches a reminder point, Cribo creates a draft using a template or an optional AI writing service.
3. **Review and decide.** An Account Manager can read and edit the draft, then approve or reject it. The app does not send customer emails automatically.
4. **Keep a record.** Approved notices enter a demo outbox, and the action is recorded in the audit history.
5. **Track exchange rates.** When an invoice is issued, its exchange rate is locked so later market changes do not rewrite the original invoice rate.

## Getting started

### What you need

- Python 3.11 or newer
- Node.js 20.19+ or 22.12+
- Git

### 1. Download the project

```bash
git clone https://github.com/scarlettval/ar-fx-sync-prototype.git
cd ar-fx-sync-prototype
```

### 2. Configure the app

Copy the example settings file:

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux**

```bash
cp .env.example .env
```

The default settings work without external API keys. Keep any real API keys in your local `.env` file; never commit that file. The `.env.example` file contains safe example settings.

### 3. Install and prepare the backend

```bash
python -m venv .venv
```

Activate the environment:

**Windows PowerShell**

```powershell
.venv\Scripts\Activate.ps1
```

**macOS / Linux**

```bash
source .venv/bin/activate
```

Install the required packages and load the sample invoices:

```bash
pip install -r backend/requirements.txt
cd backend
python seed_demo.py --reset
```

`--reset` clears existing invoice data before adding the sample records. Use it only when you are comfortable resetting the demo data.

The sample data includes invoices in different stages and two demo accounts:

| Username          | Role                                                               |
| ----------------- | ------------------------------------------------------------------ |
| `account.manager` | Creates and manages invoices; reviews and approves reminder drafts |
| `cfo`             | Views records and archives fully paid invoices                     |

Both accounts use the password configured by `DEMO_USER_PASSWORD` in `.env` (default: `demo-password`).

### 4. Start the app

Start the backend from the `backend` folder:

```bash
python -m uvicorn main:app --reload
```

In a second terminal, from the project folder, install and start the interface:

```bash
cd frontend
npm install
npm run dev
```

Open the frontend address shown in the terminal to use Cribo.

## How to use the demo

Sign in with the `account.manager` demo account, then:

1. Open the **Dashboard** to review invoice totals and outstanding items.
2. Go to **Demo Controls** and choose **Run aging** to create reminder drafts for invoices that have reached a reminder stage.
3. Open **Review Workbench** to inspect a draft, edit its wording, and approve or reject it.
4. Visit **Outbox & Audit** to see approved notices queued for dispatch and the recorded action history.
5. Open **Invoices** to create an invoice, use the sample purchase-order text to fill suggested details, and issue the invoice to lock its exchange rate.

You can also sign in as `cfo` to see the difference in role permissions. The CFO can view records and archive fully paid invoices, but cannot create, issue, or approve invoices and reminders.

## Human controls and validation

Cribo is designed so that generated text does not make business decisions:

- **Approval is required:** a reminder remains a draft until an authorized Account Manager approves it.
- **Important changes are checked:** reminders cannot be approved if an invoice has been paid, archived, or changed since the draft was created, unless an allowed override reason is provided.
- **Duplicate reminders are prevented:** each invoice can receive only one reminder for each stage.
- **Invoice facts come from the records:** amounts, invoice numbers, purchase-order numbers, and due dates are filled in by the application, not generated by the AI.
- **Actions are traceable:** invoice and approval actions are recorded with the acting user and a SHA-256 audit hash.

The project includes automated tests for invoice stages, approvals, exchange-rate handling, purchase-order extraction, access roles, audit records, and failure scenarios.

**Validation result:** 102 tests passed. Tests use isolated demo data and simulated external services; they do not require calls to Gemini, Claude, or the exchange-rate provider.

To run the tests from the project folder with the Python environment activated:

```bash
pytest
```

Further evidence, false-positive/negative analysis and remaining risks are in [`model_card.md`](model_card.md).

## Configuration options

The app runs with offline demo settings by default. You can optionally edit `.env` to enable:

| Setting                                | Purpose                                                          |
| -------------------------------------- | ---------------------------------------------------------------- |
| `COPILOT_PROVIDER`                     | Use `mock` templates, `gemini`, or `claude` for reminder drafts  |
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | API key for the selected AI provider                             |
| `FX_PROVIDER`                          | Use fixed demo rates (`mock`) or reference rates (`frankfurter`) |
| `DEMO_USER_PASSWORD`                   | Set the password for the sample accounts                         |

Restart the backend after changing `.env`. See `.env.example` for the full list of settings.

## Known limitations

This is a working course prototype, not a production financial system.

- The demo uses sample accounts and does not include production sign-in features such as MFA or password recovery.
- Invoice aging is started manually from the app; an automatic hourly scheduler is not included.
- The outbox demonstrates approved notices but does not send real emails.
- Purchase-order extraction accepts plain UTF-8 text (raw or base64-encoded); PDF and OCR extraction are not included.
- AI drafting and live exchange-rate lookup are optional. The app uses offline templates and fixed demo rates by default.
- Performance at large production volumes and full accessibility compliance have not been verified.

## Project contents

- `backend/` — invoice workflows and application services
- `frontend/` — dashboard, invoice pages, review workbench, outbox, and audit views
- `tests/` — automated validation tests
- `diagrams/` — architecture and UML diagrams
- `.env.example` — safe configuration template
- `model_card.md` — system behavior, risks, validation evidence, and AI assistance notes
- `CONTRIBUTING.md` — contribution and project check instructions
- `LICENSE` — MIT License

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md) for the project's contribution guidelines and checks. Cribo is released under the [MIT License](LICENSE).
