"""Step 6 tests: tools, the agent loop, human approval, provider formats, MCP. Fake AI + temp database."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent as agent_mod
from app.agent import PENDING, decide, run_agent
from app.config import Settings
from app.industries import Industry
from app.llm import AgentReply, GeminiChatModel, OllamaChatModel, ToolCall
from app.main import app, get_chat_model, get_retriever
from app.tools import TOOLS, ToolContext, check_args, run_tool, tools_for


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def ctx(tmp_path):
    return ToolContext("banking", None, tmp_path / "test.db")


BANK = Industry(id="banking", name="Banking", description="d", system_prompt="You help bank customers.",
                tools=["search_documents", "calculate_emi", "block_card", "check_loan_eligibility"])


# ---------- tools ----------

def test_emi_is_exact(ctx):
    assert run(run_tool(TOOLS["calculate_emi"], {"principal": 500000, "annual_rate_percent": 10, "months": 60}, ctx))["emi"] == 10624


def test_emi_rejects_bad_input(ctx):
    assert "error" in run(run_tool(TOOLS["calculate_emi"], {"principal": -1, "annual_rate_percent": 10, "months": 60}, ctx))


def test_loan_eligibility_rules(ctx):
    ok = run(run_tool(TOOLS["check_loan_eligibility"], {"age": 25, "monthly_salary": 30000, "years_in_current_job": 2}, ctx))
    bad = run(run_tool(TOOLS["check_loan_eligibility"], {"age": 19, "monthly_salary": 20000, "years_in_current_job": 0.5}, ctx))
    assert ok["eligible"] is True
    assert bad["eligible"] is False and len(bad["reasons"]) == 3


def test_block_card_changes_database(ctx):
    assert run(run_tool(TOOLS["block_card"], {"card_last4": "4321"}, ctx))["status"] == "blocked"
    assert "error" in run(run_tool(TOOLS["block_card"], {"card_last4": "0000"}, ctx))


def test_track_order_and_leave_and_claim(ctx):
    assert run(run_tool(TOOLS["track_order"], {"order_id": "od1001"}, ctx))["status"] == "shipped"
    assert run(run_tool(TOOLS["get_leave_balance"], {"employee_id": "E101"}, ctx))["days_left"]["casual"] == 7
    assert run(run_tool(TOOLS["get_claim_status"], {"claim_id": "CL5002"}, ctx))["status"] == "approved"


def test_apply_leave_checks_balance(ctx):
    args = {"employee_id": "E102", "leave_type": "casual", "days": 5, "start_date": "2026-12-10"}
    assert "Only 2" in run(run_tool(TOOLS["apply_leave"], args, ctx))["error"]


def test_ticket_create_then_status(ctx):
    t = run(run_tool(TOOLS["create_ticket"], {"category": "card", "priority": "high", "summary": "x"}, ctx))
    assert run(run_tool(TOOLS["get_ticket_status"], {"ticket_id": t["ticket_id"]}, ctx))["status"] == "open"


def test_check_args_catches_missing_and_bad_enum():
    assert "Missing" in check_args(TOOLS["track_order"], {})
    assert "must be one of" in check_args(TOOLS["create_ticket"], {"category": "x", "priority": "super", "summary": "s"})


def test_tools_follow_industry_yaml_list():
    assert [t.name for t in tools_for("banking", ["calculate_emi", "not_a_tool"])] == ["calculate_emi"]
    names = {t.name for t in tools_for("hr")}
    assert "get_leave_balance" in names and "block_card" not in names


# ---------- agent loop ----------

class ScriptedModel:
    """Plays a fixed script of AI turns and remembers what it was sent."""

    def __init__(self, *turns: AgentReply):
        self.turns = list(turns)
        self.seen: list[list[dict]] = []

    async def agent_turn(self, system, messages, tools):
        self.seen.append(json.loads(json.dumps(messages, default=str)))
        return self.turns.pop(0)


def test_read_tool_runs_automatically_and_result_goes_back_to_ai(ctx):
    model = ScriptedModel(
        AgentReply("", [ToolCall("c1", "calculate_emi", {"principal": 500000, "annual_rate_percent": 10, "months": 60})]),
        AgentReply("Your EMI is Rs 10,624."),
    )
    result = run(run_agent(model, BANK, [{"role": "user", "content": "EMI?"}], ctx))
    assert result.reply == "Your EMI is Rs 10,624."
    assert result.steps[0].tool == "calculate_emi" and result.steps[0].status == "done"
    tool_msg = model.seen[1][-1]
    assert tool_msg["role"] == "tool" and tool_msg["content"]["emi"] == 10624


def test_write_tool_waits_for_approval_then_runs(ctx):
    model = ScriptedModel(AgentReply("", [ToolCall("c1", "block_card", {"card_last4": "4321"})]), AgentReply("Blocked!"))
    first = run(run_agent(model, BANK, [{"role": "user", "content": "block 4321"}], ctx))
    assert first.pending is not None and first.steps[-1].status == "waiting_for_approval"
    assert first.pending.id in PENDING

    result = run(decide(model, {"banking": BANK}, first.pending.id, True, lambda i: ctx))
    assert result.reply == "Blocked!"
    assert result.steps[-1].status == "approved"
    assert first.pending.id not in PENDING  # can't approve twice


def test_rejected_action_is_not_run(ctx):
    model = ScriptedModel(AgentReply("", [ToolCall("c1", "block_card", {"card_last4": "4321"})]), AgentReply("OK, not blocked."))
    first = run(run_agent(model, BANK, [{"role": "user", "content": "block 4321"}], ctx))
    result = run(decide(model, {"banking": BANK}, first.pending.id, False, lambda i: ctx))
    assert result.steps[-1].status == "rejected"
    status = run(run_tool(TOOLS["track_order"], {"order_id": "OD1001"}, ctx))  # db still fine
    assert status["status"] == "shipped"


def test_unknown_tool_is_refused(ctx):
    model = ScriptedModel(AgentReply("", [ToolCall("c1", "delete_everything", {})]), AgentReply("Sorry."))
    result = run(run_agent(model, BANK, [{"role": "user", "content": "x"}], ctx))
    assert result.steps[0].status == "error" and "Unknown tool" in result.steps[0].result["error"]


def test_step_limit(ctx, monkeypatch):
    monkeypatch.setattr(agent_mod, "MAX_STEPS", 2)
    loop = AgentReply("", [ToolCall("c", "calculate_emi", {"principal": 1, "annual_rate_percent": 1, "months": 1})])
    model = ScriptedModel(loop, loop, loop)
    assert "too many steps" in run(run_agent(model, BANK, [{"role": "user", "content": "x"}], ctx)).reply


# ---------- API ----------

def test_agent_api_flow(tmp_path, monkeypatch):
    monkeypatch.setattr("app.store.DB_PATH", tmp_path / "api.db")
    model = ScriptedModel(AgentReply("", [ToolCall("c1", "block_card", {"card_last4": "4321"})]), AgentReply("Done, blocked."))
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_chat_model] = lambda: model
    app.dependency_overrides[get_retriever] = lambda: None
    try:
        client = TestClient(app)
        first = client.post("/api/agent", json={"industry_id": "banking", "messages": [{"role": "user", "content": "block 4321"}]}).json()
        assert first["pending"]["tool"] == "block_card"
        second = client.post("/api/agent/decide", json={"pending_id": first["pending"]["id"], "approve": True}).json()
        assert second["reply"] == "Done, blocked." and second["pending"] is None
        assert client.post("/api/agent/decide", json={"pending_id": "nope", "approve": True}).status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


# ---------- provider formats ----------

def capture(reply: dict):
    seen: dict = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=reply)

    return seen, httpx.MockTransport(handler)


TOOL_SPEC = [{"name": "track_order", "description": "d", "parameters": TOOLS["track_order"].parameters}]
HISTORY = [
    {"role": "user", "content": "where is OD1001?"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "name": "track_order", "args": {"order_id": "OD1001"}}],
     "raw": None, "provider": "x"},
    {"role": "tool", "tool_call_id": "call_1", "name": "track_order", "content": {"status": "shipped"}},
]


def test_gemini_agent_format():
    reply = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "track_order", "args": {"order_id": "OD1002"}}}]}}]}
    seen, transport = capture(reply)
    model = GeminiChatModel(Settings(gemini_api_key="k"), transport=transport)
    out = run(model.agent_turn("sys", HISTORY, TOOL_SPEC))
    assert out.tool_calls[0].name == "track_order" and out.tool_calls[0].args == {"order_id": "OD1002"}
    body = seen["body"]
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "track_order"
    assert body["contents"][1]["parts"][0]["functionCall"]["name"] == "track_order"
    assert body["contents"][2]["parts"][0]["functionResponse"]["response"]["result"] == {"status": "shipped"}


def test_ollama_agent_format():
    reply = {"message": {"content": "", "tool_calls": [{"function": {"name": "track_order", "arguments": {"order_id": "OD1"}}}]}}
    seen, transport = capture(reply)
    out = run(OllamaChatModel(Settings(), transport=transport).agent_turn("sys", HISTORY, TOOL_SPEC))
    assert out.tool_calls[0].args == {"order_id": "OD1"}
    roles = [m["role"] for m in seen["body"]["messages"]]
    assert roles == ["system", "user", "assistant", "tool"]


# ---------- MCP ----------

def test_mcp_tools_have_schemas_and_safety_hints():
    from app.mcp_server import mcp_tool

    block = mcp_tool(TOOLS["block_card"])
    search = mcp_tool(TOOLS["search_documents"])
    assert block.annotations.destructive_hint is True
    assert search.annotations.read_only_hint is True
    assert "industry" in search.input_schema["required"]  # shared tools need to know the industry
