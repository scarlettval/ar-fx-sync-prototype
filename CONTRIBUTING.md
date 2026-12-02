# Contributing

Thanks for your interest in the AR & FX Synchronization Engine. This started as a course prototype (CEN 5035), so the scope is deliberately small. Issues and pull requests are welcome, especially bug reports with steps to reproduce.

## Getting set up

Follow [Getting Started](README.md#getting-started) in the README to install the backend and frontend and load the demo data. Configuration lives in a `.env` file at the repository root: copy [`.env.example`](.env.example) and edit it.

## Before you open a pull request

1. **Branch from `main`** with a short descriptive name, e.g. `fix/stale-override-message`.
2. **Run the test suite** from the repository root. Every test must pass:
   ```bash
   pytest
   ```
3. **Add a test for your change.** Tests live in `tests/` and are grouped by requirement (FR-01…FR-06, NFR-01…NFR-06). Put yours in the matching file and name the requirement in its docstring. Bug fixes should include a test that fails without the fix.
4. **Check the frontend builds** if you touched `frontend/`:
   ```bash
   cd frontend && npm run build
   ```
5. **Update the docs** when behavior changes: the README tables, and `model_card.md` if you add or change a guardrail rule.

## Ground rules for changes

These protect the project's core guarantees. A pull request that weakens one needs a clear reason in its description.

- **No customer message without human approval.** Only `POST /workbench/approve-draft`, by a signed-in Account Manager, may put anything in the outbox. Generated text (copilot, PO extraction) is always a suggestion.
- **Locked FX rates never change** after an invoice is issued.
- **Every state change writes an audit entry**, with the actor taken from the session, never from the request body.
- **Deterministic mocks stay the default**, so the project runs offline with no API keys. New providers go behind the existing adapter interfaces (`FxProvider`, `DraftCopilotService`, `DispatchGateway`, `PoExtractionAdapter`) and are selected with an environment variable.

## Commit messages

Use the imperative mood and say *why* in the body when it isn't obvious:

```
Restrict archival to paid invoices

FR-05 requires balance = 0 before archiving; unpaid invoices now return 409.
```

## Data and secrets

- **Never commit real customer data, credentials or API keys.** Use the seed script or invented values. `.env` and `*.db` files are git-ignored. Keep it that way.
- Report security problems privately to the repository owner through GitHub rather than in a public issue.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
