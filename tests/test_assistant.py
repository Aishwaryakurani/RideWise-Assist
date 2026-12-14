"""Integration tests for assistant orchestration and Flask API endpoints."""

from types import SimpleNamespace

from ridewise_assist.assistant import RideWiseAssistant
from ridewise_assist.llm_client import LLMUnavailableError
from ridewise_assist.web import create_app


class FakeLLMClient:
    """Deterministic fake OpenAI client that exercises tool calls and multi-turn history."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    def chat_completion(self, messages, tools=None, temperature=0.1):
        if self.fail:
            raise LLMUnavailableError("Simulated rate limit", "429")
        self.calls += 1
        last = messages[-1]
        if last["role"] == "user" and tools:
            tc = SimpleNamespace(
                id="call_1",
                function=SimpleNamespace(
                    name="get_booking_details",
                    arguments='{"booking_id": "B-0001"}',
                ),
            )
            msg = SimpleNamespace(content="", tool_calls=[tc])
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        msg = SimpleNamespace(
            content="Booking B-0001 had a 20-minute late return covered by the GOLD 30-minute grace period (₹0 fee).",
            tool_calls=None,
        )
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_flask_session_and_chat_flow():
    assistant = RideWiseAssistant(llm_client=FakeLLMClient())
    app = create_app(assistant=assistant)
    client = app.test_client()

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["db_ok"] is True

    # Invalid customer rejected cleanly
    bad_sess = client.post("/api/session", json={"role": "customer", "customer_id": "CUST9999"})
    assert bad_sess.status_code == 400

    # Valid customer session
    good_sess = client.post("/api/session", json={"role": "customer", "customer_id": "CUST0001"})
    assert good_sess.status_code == 200
    sid = good_sess.get_json()["session_id"]

    chat_res = client.post("/api/chat", json={"session_id": sid, "message": "Check B-0001"})
    assert chat_res.status_code == 200
    body = chat_res.get_json()
    assert body["ok"] is True
    assert "GOLD" in body["reply"]
    assert len(body["trace"]["calculations"]) == 1

    # New conversation produces distinct empty session
    sess2 = client.post("/api/session", json={"role": "support_agent"})
    assert sess2.status_code == 200
    sid2 = sess2.get_json()["session_id"]
    assert sid2 != sid
    assert len(assistant.get_session(sid2).history) == 0


def test_llm_unavailable_returns_503_gracefully():
    assistant = RideWiseAssistant(llm_client=FakeLLMClient(fail=True))
    app = create_app(assistant=assistant)
    client = app.test_client()

    sid = client.post("/api/session", json={"role": "support_agent"}).get_json()["session_id"]
    res = client.post("/api/chat", json={"session_id": sid, "message": "Hello"})
    assert res.status_code == 503
    data = res.get_json()
    assert data["ok"] is False
    assert data["error_type"] == "llm_unavailable"
