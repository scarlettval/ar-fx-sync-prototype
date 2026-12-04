"""Claude and Gemini draft copilots (FR-06) and Frankfurter FX provider (FR-02).

No test touches the network: Claude gets a fake client, Gemini and Frankfurter an httpx mock
transport, so the suite runs offline and costs nothing.
"""
import json
from types import SimpleNamespace

import httpx
import pytest

import aging_service
from copilot import (
    ClaudeDraftCopilotService,
    CopilotUnavailableError,
    GeminiDraftCopilotService,
    build_copilot,
)
from fx_service import (
    FrankfurterFxProvider,
    FxProviderError,
    UnsupportedPairError,
    build_fx_provider,
    fx_service,
)
from helpers import AS_OF, create_issued_invoice, run_aging


# --- Claude draft copilot -----------------------------------------------------------

class FakeClaude:
    """Stands in for anthropic.Anthropic(); records the request and returns a canned answer."""

    def __init__(self, text=None, stop_reason="end_turn", error=None):
        self.calls = []
        self._text = text if text is not None else json.dumps(
            {"subject_prefix": "Friendly Payment Reminder", "opening": "Just a heads-up that payment is coming due soon."}
        )
        self._stop_reason = stop_reason
        self._error = error
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return SimpleNamespace(
            stop_reason=self._stop_reason,
            content=[SimpleNamespace(type="text", text=self._text)],
        )


def _invoice(**overrides):
    fields = dict(
        invoice_number="INV-9001",
        po_number="PO-77",
        customer_id=42,
        due_date=AS_OF,
        base_currency="USD",
        foreign_currency="CAD",
        subtotal_base=1000.0,
        balance_due=1000.0,
        exchange_rate_locked=1.36,
        total_foreign=1360.0,
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_claude_writes_opening_and_code_writes_the_facts():
    fake = FakeClaude()
    draft = ClaudeDraftCopilotService(client=fake, model="claude-opus-5-5").generate_notice(_invoice(), "-7d")

    assert draft.suggested_tone == "friendly_reminder"  # tone comes from the stage table
    assert draft.email_subject == "Friendly Payment Reminder: INV-9001 (PO #PO-77)"
    assert draft.email_body.startswith("Just a heads-up that payment is coming due soon.")
    assert "Current Balance Due: 1360.00 CAD" in draft.email_body
    assert "PO Number: PO-77" in draft.email_body


def test_claude_request_uses_schema_low_effort_and_no_amounts():
    fake = FakeClaude()
    ClaudeDraftCopilotService(client=fake, model="claude-opus-5-5").generate_notice(_invoice(), "+30d")

    call = fake.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["effort"] == "low"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["fallbacks"] == "default"
    prompt = call["messages"][0]["content"]
    assert "30 days past due" in prompt
    # Amounts and identifiers never reach the model; code adds them afterwards.
    assert "1360" not in prompt and "INV-9001" not in prompt and "PO-77" not in prompt


@pytest.mark.parametrize(
    "fake",
    [
        FakeClaude(stop_reason="refusal"),
        FakeClaude(stop_reason="max_tokens"),
        FakeClaude(text="not json"),
        FakeClaude(text=json.dumps({"subject_prefix": "", "opening": "x"})),
        FakeClaude(text=json.dumps({"subject_prefix": "Hi", "opening": "x" * 5000})),
        FakeClaude(error=RuntimeError("connection reset")),
    ],
    ids=["refusal", "cut-off", "malformed", "empty", "too-long", "api-error"],
)
def test_claude_bad_answers_become_copilot_unavailable(fake):
    with pytest.raises(CopilotUnavailableError):
        ClaudeDraftCopilotService(client=fake).generate_notice(_invoice(), "due")


def test_aging_run_with_claude_creates_pending_drafts(client):
    aging_service.copilot_service = ClaudeDraftCopilotService(client=FakeClaude())
    invoice = create_issued_invoice(client, due_in_days=7)

    result = run_aging(client)
    assert result["drafts_created"] == 1
    draft = client.get("/api/v1/workbench/drafts").json()[0]
    assert draft["invoice_id"] == invoice["id"]
    assert draft["status"] == "pending_review"  # still needs a human (NFR-01)
    assert draft["email_subject"].startswith("Friendly Payment Reminder")


def test_aging_run_survives_claude_outage_and_retries_later(client):
    aging_service.copilot_service = ClaudeDraftCopilotService(client=FakeClaude(error=RuntimeError("503")))
    create_issued_invoice(client, due_in_days=7)

    failed = run_aging(client)
    assert failed["drafts_created"] == 0
    assert failed["generation_failures"] == 1

    aging_service.copilot_service = ClaudeDraftCopilotService(client=FakeClaude())
    assert run_aging(client)["drafts_created"] == 1  # no stage was claimed, so the retry works


def test_build_copilot_accepts_claude_without_contacting_the_api():
    service = build_copilot("claude")
    assert isinstance(service, ClaudeDraftCopilotService)
    assert isinstance(build_copilot("gemini"), GeminiDraftCopilotService)
    with pytest.raises(ValueError):
        build_copilot("gpt")


# --- Gemini draft copilot ------------------------------------------------------------

def _gemini_ok(text=None, finish="STOP"):
    text = text if text is not None else json.dumps(
        {"subject_prefix": "Payment Due Today", "opening": "A quick reminder that payment is due today."}
    )
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]})


def _gemini(handler, api_key="test-key"):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GeminiDraftCopilotService(client=client, model="gemini-test", api_key=api_key)


def test_gemini_writes_opening_and_code_writes_the_facts():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-goog-api-key")
        seen["body"] = json.loads(request.content)
        return _gemini_ok()

    draft = _gemini(handler).generate_notice(_invoice(), "due")

    assert draft.suggested_tone == "due_today"
    assert draft.email_subject == "Payment Due Today: INV-9001 (PO #PO-77)"
    assert "Current Balance Due: 1360.00 CAD" in draft.email_body
    assert seen["url"].endswith("/models/gemini-test:generateContent")  # key is not in the URL
    assert seen["key"] == "test-key"
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    prompt = seen["body"]["contents"][0]["parts"][0]["text"]
    assert "1360" not in prompt and "INV-9001" not in prompt


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(429, json={"error": {"message": "quota"}}),
        lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}),
        lambda r: _gemini_ok(finish="MAX_TOKENS"),
        lambda r: _gemini_ok(text="not json"),
        lambda r: _gemini_ok(text=json.dumps({"subject_prefix": "Hi", "opening": ""})),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    ],
    ids=["quota", "blocked", "cut-off", "malformed", "empty", "offline"],
)
def test_gemini_bad_answers_become_copilot_unavailable(handler):
    with pytest.raises(CopilotUnavailableError):
        _gemini(handler).generate_notice(_invoice(), "+7d")


def test_gemini_without_key_fails_without_calling_the_api():
    def handler(request):
        raise AssertionError("should not be called")

    with pytest.raises(CopilotUnavailableError, match="GEMINI_API_KEY"):
        _gemini(handler, api_key="").generate_notice(_invoice(), "due")


def test_aging_run_with_gemini_creates_pending_drafts(client):
    aging_service.copilot_service = _gemini(lambda r: _gemini_ok())
    create_issued_invoice(client, due_in_days=7)

    assert run_aging(client)["drafts_created"] == 1
    draft = client.get("/api/v1/workbench/drafts").json()[0]
    assert draft["status"] == "pending_review"
    assert draft["email_subject"].startswith("Payment Due Today")


# --- Frankfurter FX provider ---------------------------------------------------------

def _frankfurter(handler):
    return FrankfurterFxProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_frankfurter_parses_rate_and_sends_pair():
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, json={"amount": 1.0, "base": "USD", "date": "2026-12-03", "rates": {"CAD": 1.426}})

    assert _frankfurter(handler).get_spot_rate("usd", "cad") == pytest.approx(1.426)
    assert seen == {"base": "USD", "symbols": "CAD"}


def test_frankfurter_same_currency_skips_the_network():
    def handler(request):
        raise AssertionError("should not be called")

    assert _frankfurter(handler).get_spot_rate("EUR", "EUR") == 1.0


def test_frankfurter_unknown_currency_is_unsupported_pair():
    provider = _frankfurter(lambda r: httpx.Response(404, json={"message": "not found"}))
    with pytest.raises(UnsupportedPairError):
        provider.get_spot_rate("USD", "XYZ")


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    ],
    ids=["server-error", "offline"],
)
def test_frankfurter_outage_is_provider_error(handler):
    with pytest.raises(FxProviderError):
        _frankfurter(handler).get_spot_rate("USD", "CAD")


def test_frankfurter_outage_falls_back_to_cached_rate(client):
    state = {"down": False}

    def handler(request):
        if state["down"]:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json={"rates": {"CAD": 1.42}})

    fx_service.provider = _frankfurter(handler)
    assert client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()["rate"] == 1.42

    state["down"] = True
    fx_service.force_stale("USD", "CAD")
    stale = client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()
    assert stale["rate"] == 1.42
    assert stale["is_stale"] is True


def test_demo_controls_with_frankfurter(client):
    fx_service.provider = _frankfurter(lambda r: httpx.Response(200, json={"rates": {"CAD": 1.42}}))
    # Outage simulation still works; moving a rate only works on the mock.
    assert client.post("/api/v1/demo/fx-outage", json={"enabled": True}).status_code == 200
    moved = client.post("/api/v1/demo/fx-rate", json={"base_currency": "USD", "quote_currency": "CAD", "rate": 1.5})
    assert moved.status_code == 409


def test_build_fx_provider():
    assert isinstance(build_fx_provider("frankfurter"), FrankfurterFxProvider)
    with pytest.raises(ValueError):
        build_fx_provider("bloomberg")
