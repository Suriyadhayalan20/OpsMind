"""Step 6: the AI agent loop.

    user message
       ↓
    AI thinks → wants a tool?  ──no──→  final answer ✅
       │ yes
       ↓
    READ tool (lookup, calculate)  → we run it → result back to the AI → loop again
    WRITE tool (block card, refund) → STOP and ask a human: Approve / Reject
                                      → then run it (or not) → result back to the AI → loop again

Safety limits: at most MAX_STEPS AI turns, unknown tools are refused, inputs are checked,
and the AI never runs anything itself - our code does.
"""

import time
import uuid
from dataclasses import dataclass, field

from app.config import BASE_DIR
from app.industries import Industry
from app.llm import ChatModel, ToolCall
from app.tools import TOOLS, Tool, ToolContext, run_tool, tools_for

AGENT_PROMPT_FILE = BASE_DIR / "prompts" / "agent.md"
MAX_STEPS = 6
PENDING_TTL_SECONDS = 15 * 60


@dataclass
class Step:
    tool: str
    args: dict
    result: dict | None
    status: str  # "done" | "approved" | "rejected" | "waiting_for_approval" | "error"


@dataclass
class PendingAction:
    """An agent paused, waiting for a human to approve a WRITE tool."""

    id: str
    industry_id: str
    messages: list[dict]  # conversation so far (our neutral format)
    queue: list[ToolCall]  # tool calls still to handle in this turn; queue[0] is the one waiting
    steps: list[Step]
    turns_used: int
    created: float = field(default_factory=time.time)


@dataclass
class AgentResult:
    reply: str
    steps: list[Step]
    pending: PendingAction | None = None


# In-memory store of paused agents. Fine for one server; a real app would use Redis or a database.
PENDING: dict[str, PendingAction] = {}


def build_agent_prompt(industry: Industry) -> str:
    return AGENT_PROMPT_FILE.read_text(encoding="utf-8").replace("{{industry_prompt}}", industry.system_prompt.strip())


def tool_specs(tools: list[Tool]) -> list[dict]:
    return [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in tools]


async def _handle_calls(
    queue: list[ToolCall], messages: list[dict], steps: list[Step], allowed: dict[str, Tool], ctx: ToolContext
) -> list[ToolCall]:
    """Run tool calls in order. Returns the remaining queue if we must stop for approval (queue[0] waits)."""
    while queue:
        call = queue[0]
        tool = allowed.get(call.name)
        if tool is None:
            result = {"error": f"Unknown tool '{call.name}'. Use only the tools you were given."}
            steps.append(Step(call.name, call.args, result, "error"))
        elif tool.needs_approval:
            steps.append(Step(call.name, call.args, None, "waiting_for_approval"))
            return queue
        else:
            result = await run_tool(tool, call.args, ctx)
            steps.append(Step(call.name, call.args, result, "error" if "error" in result else "done"))
        messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": result})
        queue = queue[1:]
    return []


async def _loop(
    model: ChatModel, industry: Industry, messages: list[dict], steps: list[Step], ctx: ToolContext,
    turns_used: int, provider: str,
) -> AgentResult:
    tools = tools_for(industry.id, industry.tools)
    allowed = {t.name: t for t in tools}
    system = build_agent_prompt(industry)
    while turns_used < MAX_STEPS:
        reply = await model.agent_turn(system, messages, tool_specs(tools))
        turns_used += 1
        messages.append({
            "role": "assistant",
            "content": reply.text,
            "tool_calls": [{"id": c.id, "name": c.name, "args": c.args} for c in reply.tool_calls],
            "raw": reply.raw,
            "provider": provider,
        })
        if not reply.tool_calls:
            return AgentResult(reply.text.strip(), steps)
        waiting = await _handle_calls(list(reply.tool_calls), messages, steps, allowed, ctx)
        if waiting:
            pending = PendingAction(uuid.uuid4().hex, industry.id, messages, waiting, steps, turns_used)
            PENDING[pending.id] = pending
            tool = allowed[waiting[0].name]
            return AgentResult(f"I need your approval to run: {tool.describe(waiting[0].args)}", steps, pending)
    return AgentResult("Sorry, this took too many steps. Please try a simpler request.", steps)


async def run_agent(
    model: ChatModel, industry: Industry, history: list[dict], ctx: ToolContext, provider: str = "unknown"
) -> AgentResult:
    """history = [{"role": "user"|"assistant", "content": "..."}], last one from the user."""
    messages = [{"role": m["role"], "content": m["content"]} for m in history]
    return await _loop(model, industry, messages, [], ctx, 0, provider)


async def decide(
    model: ChatModel, industries: dict[str, Industry], pending_id: str, approve: bool, ctx_factory, provider: str = "unknown"
) -> AgentResult:
    """A human clicked Approve or Reject. Run (or skip) the waiting tool, then let the agent continue."""
    _drop_old()
    pending = PENDING.pop(pending_id, None)
    if pending is None:
        raise KeyError("This approval request expired or was already used.")
    industry = industries[pending.industry_id]
    ctx: ToolContext = ctx_factory(industry.id)
    call, rest = pending.queue[0], pending.queue[1:]
    step = pending.steps[-1]
    if approve:
        result = await run_tool(TOOLS[call.name], call.args, ctx)
        step.status, step.result = ("error" if "error" in result else "approved"), result
    else:
        result = {"status": "rejected", "note": "A human rejected this action. Do not retry it; tell the user."}
        step.status, step.result = "rejected", result
    pending.messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": result})

    allowed = {t.name: t for t in tools_for(industry.id, industry.tools)}
    waiting = await _handle_calls(rest, pending.messages, pending.steps, allowed, ctx)
    if waiting:
        again = PendingAction(uuid.uuid4().hex, industry.id, pending.messages, waiting, pending.steps, pending.turns_used)
        PENDING[again.id] = again
        return AgentResult(f"I need your approval to run: {allowed[waiting[0].name].describe(waiting[0].args)}", pending.steps, again)
    return await _loop(model, industry, pending.messages, pending.steps, ctx, pending.turns_used, provider)


def _drop_old() -> None:
    cutoff = time.time() - PENDING_TTL_SECONDS
    for key in [k for k, p in PENDING.items() if p.created < cutoff]:
        PENDING.pop(key, None)
