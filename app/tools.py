"""Step 6: tools the AI agent can use.

A TOOL = a normal Python function + a description + an input form (JSON schema).
The AI reads the description and decides WHEN to call it and WITH WHAT values.
Our code runs the function - the AI never touches the database directly.

Two kinds:
- READ tools (look something up, calculate)  -> run automatically
- WRITE tools (block a card, create a refund) -> needs_approval=True -> a HUMAN must click Approve first

Why tools? The AI is bad at maths and doesn't know live data (order status, leave balance).
Tools give it exact answers. (Remember the EMI mistake in Step 1? calculate_emi fixes that.)
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import store


@dataclass
class ToolContext:
    industry_id: str
    retriever: Any = None  # app.rag.Retriever, for search_documents
    db_path: Path | None = None  # tests use a temporary database


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON schema of the input
    func: Callable[[dict, ToolContext], Awaitable[dict] | dict]
    needs_approval: bool = False
    industries: set[str] = field(default_factory=set)  # empty = every industry

    def describe(self, args: dict) -> str:
        """Short human text for the approval button, e.g. 'block_card(card_last4=4321)'."""
        return f"{self.name}(" + ", ".join(f"{k}={v}" for k, v in args.items()) + ")"


def schema(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


# --------------------------------------------------------------------------- common tools

async def search_documents(args: dict, ctx: ToolContext) -> dict:
    if ctx.retriever is None:
        return {"error": "Document search is not available (no index built)."}
    hits = await ctx.retriever.search(ctx.industry_id, args["query"])
    if not hits:
        return {"results": [], "note": "No matching company documents."}
    return {"results": [{"source": h.chunk.source, "section": h.chunk.section, "text": h.chunk.text} for h in hits]}


def create_ticket(args: dict, ctx: ToolContext) -> dict:
    with store.connect(ctx.db_path) as con:
        cur = con.execute(
            "INSERT INTO tickets (industry, category, priority, summary, status, created) VALUES (?,?,?,?,?,?)",
            (ctx.industry_id, args["category"], args["priority"], args["summary"], "open", store.now()),
        )
        return {"ticket_id": f"T-{cur.lastrowid}", "status": "open"}


def get_ticket_status(args: dict, ctx: ToolContext) -> dict:
    raw = str(args["ticket_id"]).upper().removeprefix("T-")
    with store.connect(ctx.db_path) as con:
        row = con.execute("SELECT * FROM tickets WHERE id = ?", (raw,)).fetchone() if raw.isdigit() else None
    if not row:
        return {"error": f"Ticket {args['ticket_id']} not found."}
    return {"ticket_id": f"T-{row['id']}", "status": row["status"], "priority": row["priority"], "summary": row["summary"]}


# --------------------------------------------------------------------------- banking

def calculate_emi(args: dict, ctx: ToolContext) -> dict:
    """EMI = P x r x (1+r)^n / ((1+r)^n - 1),  r = yearly rate / 12 / 100."""
    p, rate, n = float(args["principal"]), float(args["annual_rate_percent"]), int(args["months"])
    if p <= 0 or n <= 0 or rate < 0:
        return {"error": "principal and months must be positive, rate cannot be negative."}
    r = rate / 12 / 100
    emi = p / n if r == 0 else p * r * (1 + r) ** n / ((1 + r) ** n - 1)
    return {"emi": round(emi), "total_payment": round(emi * n), "total_interest": round(emi * n - p)}


def check_loan_eligibility(args: dict, ctx: ToolContext) -> dict:
    """Rules from data/banking/loan_policy.md: age 21-60, salary >= Rs 25,000, >= 1 year in current job."""
    age, salary, years = int(args["age"]), float(args["monthly_salary"]), float(args["years_in_current_job"])
    reasons = []
    if not 21 <= age <= 60:
        reasons.append("age must be 21 to 60")
    if salary < 25000:
        reasons.append("monthly salary must be at least Rs 25,000")
    if years < 1:
        reasons.append("at least 1 year in the current job is needed")
    return {"eligible": not reasons, "reasons": reasons or ["meets all basic rules"], "source": "banking/loan_policy.md"}


def block_card(args: dict, ctx: ToolContext) -> dict:
    last4 = str(args["card_last4"])[-4:]
    with store.connect(ctx.db_path) as con:
        row = con.execute("SELECT * FROM cards WHERE last4 = ?", (last4,)).fetchone()
        if not row:
            return {"error": f"No card ending {last4} found."}
        con.execute("UPDATE cards SET status = 'blocked' WHERE last4 = ?", (last4,))
        con.execute("INSERT INTO actions (kind, detail, created) VALUES (?,?,?)", ("block_card", last4, store.now()))
    return {"card_last4": last4, "status": "blocked", "replacement": "new card in 5-7 working days, fee Rs 200"}


# --------------------------------------------------------------------------- ecommerce

def track_order(args: dict, ctx: ToolContext) -> dict:
    with store.connect(ctx.db_path) as con:
        row = con.execute("SELECT * FROM orders WHERE id = ?", (str(args["order_id"]).upper(),)).fetchone()
    if not row:
        return {"error": f"Order {args['order_id']} not found."}
    return dict(row)


def create_refund_request(args: dict, ctx: ToolContext) -> dict:
    order_id = str(args["order_id"]).upper()
    with store.connect(ctx.db_path) as con:
        if not con.execute("SELECT 1 FROM orders WHERE id = ?", (order_id,)).fetchone():
            return {"error": f"Order {order_id} not found."}
        cur = con.execute(
            "INSERT INTO actions (kind, detail, created) VALUES (?,?,?)",
            ("refund_request", json.dumps({"order_id": order_id, "reason": args["reason"]}), store.now()),
        )
    return {"refund_request_id": f"RF-{cur.lastrowid}", "order_id": order_id, "next_step": "pickup in 2 days, refund after check"}


# --------------------------------------------------------------------------- hr

def get_leave_balance(args: dict, ctx: ToolContext) -> dict:
    emp = str(args["employee_id"]).upper()
    with store.connect(ctx.db_path) as con:
        rows = con.execute("SELECT leave_type, days_left FROM leave_balance WHERE employee_id = ?", (emp,)).fetchall()
    if not rows:
        return {"error": f"Employee {emp} not found."}
    return {"employee_id": emp, "days_left": {r["leave_type"]: r["days_left"] for r in rows}}


def apply_leave(args: dict, ctx: ToolContext) -> dict:
    emp, kind, days = str(args["employee_id"]).upper(), args["leave_type"], int(args["days"])
    with store.connect(ctx.db_path) as con:
        row = con.execute(
            "SELECT days_left FROM leave_balance WHERE employee_id = ? AND leave_type = ?", (emp, kind)
        ).fetchone()
        if not row:
            return {"error": f"No {kind} leave record for {emp}."}
        if row["days_left"] < days:
            return {"error": f"Only {row['days_left']} {kind} days left."}
        con.execute(
            "UPDATE leave_balance SET days_left = days_left - ? WHERE employee_id = ? AND leave_type = ?", (days, emp, kind)
        )
        cur = con.execute(
            "INSERT INTO actions (kind, detail, created) VALUES (?,?,?)",
            ("apply_leave", json.dumps(args), store.now()),
        )
    return {"leave_request_id": f"LV-{cur.lastrowid}", "status": "sent to manager for approval", "days_left_after": row["days_left"] - days}


# --------------------------------------------------------------------------- insurance

def get_claim_status(args: dict, ctx: ToolContext) -> dict:
    with store.connect(ctx.db_path) as con:
        row = con.execute("SELECT * FROM claims WHERE id = ?", (str(args["claim_id"]).upper(),)).fetchone()
    if not row:
        return {"error": f"Claim {args['claim_id']} not found."}
    return dict(row)


def create_claim(args: dict, ctx: ToolContext) -> dict:
    with store.connect(ctx.db_path) as con:
        n = con.execute("SELECT COUNT(*) FROM claims").fetchone()[0] + 5001
        claim_id = f"CL{n}"
        con.execute(
            "INSERT INTO claims VALUES (?,?,?,?,?)",
            (claim_id, args["policy_number"], "new claim", "registered", args["description"]),
        )
    return {"claim_id": claim_id, "status": "registered", "next_step": "upload photos and documents; surveyor visits in 3 working days"}


# --------------------------------------------------------------------------- the registry

TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool("search_documents", "Search the company's policy documents. Use it for ANY question about rules, fees, limits, dates, or steps.",
             schema({"query": {"type": "string", "description": "What to look for, as a full question"}}, ["query"]),
             search_documents),
        Tool("create_ticket", "Create a support ticket for a human team to follow up.",
             schema({"category": {"type": "string"}, "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                     "summary": {"type": "string", "description": "One short sentence"}}, ["category", "priority", "summary"]),
             create_ticket, needs_approval=True),
        Tool("get_ticket_status", "Get the status of a support ticket, like T-12.",
             schema({"ticket_id": {"type": "string"}}, ["ticket_id"]), get_ticket_status),
        Tool("calculate_emi", "Calculate the monthly loan EMI exactly. Always use this instead of doing maths yourself.",
             schema({"principal": {"type": "number", "description": "Loan amount in rupees"},
                     "annual_rate_percent": {"type": "number", "description": "Yearly interest rate, e.g. 10.5"},
                     "months": {"type": "integer", "description": "Loan length in months"}},
                    ["principal", "annual_rate_percent", "months"]),
             calculate_emi, industries={"banking"}),
        Tool("check_loan_eligibility", "Check the basic personal loan rules for a customer.",
             schema({"age": {"type": "integer"}, "monthly_salary": {"type": "number"}, "years_in_current_job": {"type": "number"}},
                    ["age", "monthly_salary", "years_in_current_job"]),
             check_loan_eligibility, industries={"banking"}),
        Tool("block_card", "Block a lost or stolen debit/credit card by its last 4 digits.",
             schema({"card_last4": {"type": "string", "description": "Last 4 digits only"}}, ["card_last4"]),
             block_card, needs_approval=True, industries={"banking"}),
        Tool("track_order", "Get the delivery status of an order, like OD1001.",
             schema({"order_id": {"type": "string"}}, ["order_id"]), track_order, industries={"ecommerce"}),
        Tool("create_refund_request", "Start a refund/return for an order.",
             schema({"order_id": {"type": "string"}, "reason": {"type": "string"}}, ["order_id", "reason"]),
             create_refund_request, needs_approval=True, industries={"ecommerce"}),
        Tool("get_leave_balance", "Get an employee's remaining leave days, by employee ID like E101.",
             schema({"employee_id": {"type": "string"}}, ["employee_id"]), get_leave_balance, industries={"hr"}),
        Tool("apply_leave", "Apply for leave for an employee.",
             schema({"employee_id": {"type": "string"}, "leave_type": {"type": "string", "enum": ["casual", "sick", "earned"]},
                     "days": {"type": "integer"}, "start_date": {"type": "string", "description": "YYYY-MM-DD"}},
                    ["employee_id", "leave_type", "days", "start_date"]),
             apply_leave, needs_approval=True, industries={"hr"}),
        Tool("get_claim_status", "Get the status of an insurance claim, like CL5001.",
             schema({"claim_id": {"type": "string"}}, ["claim_id"]), get_claim_status, industries={"insurance"}),
        Tool("create_claim", "Register a new insurance claim.",
             schema({"policy_number": {"type": "string"}, "description": {"type": "string", "description": "What happened"}},
                    ["policy_number", "description"]),
             create_claim, needs_approval=True, industries={"insurance"}),
    ]
}


def tools_for(industry_id: str, names: list[str] | None = None) -> list[Tool]:
    """Tools for one industry. If the industry YAML lists `tools:`, use exactly those (all-in-one design)."""
    if names:
        return [TOOLS[n] for n in names if n in TOOLS]
    return [t for t in TOOLS.values() if not t.industries or industry_id in t.industries]


def check_args(tool: Tool, args: dict) -> str | None:
    """Small input check before running a tool. Returns an error message, or None if OK."""
    missing = [k for k in tool.parameters.get("required", []) if k not in args or args[k] in (None, "")]
    if missing:
        return f"Missing required input: {', '.join(missing)}"
    for key, spec in tool.parameters["properties"].items():
        if key in args and "enum" in spec and args[key] not in spec["enum"]:
            return f"{key} must be one of {spec['enum']}"
    return None


async def run_tool(tool: Tool, args: dict, ctx: ToolContext) -> dict:
    error = check_args(tool, args)
    if error:
        return {"error": error}
    try:
        result = tool.func(args, ctx)
        if hasattr(result, "__await__"):
            result = await result
        return result
    except (ValueError, TypeError, KeyError) as e:
        return {"error": f"Bad input: {e}"}
