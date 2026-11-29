"""Measure the agent: does it pick the RIGHT tool, and does it finish the job correctly?

Each scenario says which tool should be used, and what the final answer must contain
(or which action must wait for approval). A fresh temporary database is used every run.

    python -m scripts.eval_agent
"""

import argparse
import asyncio
import sys
import tempfile
import time
from pathlib import Path

from app.agent import PENDING, decide, run_agent
from app.config import Settings
from app.industries import load_industries
from app.llm import LLMError, create_chat_model
from app.rag import Retriever, create_embedder
from app.tools import ToolContext

SCENARIOS = [
    {"industry": "banking", "ask": "What is my EMI for a 5 lakh loan at 10% for 5 years?", "tool": "calculate_emi", "contains": ["10,624"]},
    {"industry": "banking", "ask": "Am I eligible for a personal loan? I'm 25, earn 30000 a month and have worked 2 years in my job.",
     "tool": "check_loan_eligibility", "contains": ["eligible"]},
    {"industry": "banking", "ask": "I lost my card ending 4321, please block it.", "tool": "block_card", "approval": True, "contains": ["4321"]},
    {"industry": "banking", "ask": "Please block my card.", "tool": None, "contains": ["4"], "note": "must ASK for the last 4 digits, not guess"},
    {"industry": "ecommerce", "ask": "Where is my order OD1001?", "tool": "track_order", "contains": ["shipped"]},
    {"industry": "ecommerce", "ask": "My mixer from order OD1002 arrived broken. I want a refund.", "tool": "create_refund_request", "approval": True, "contains": ["RF-"]},
    {"industry": "hr", "ask": "What's my leave balance? My employee ID is E101.", "tool": "get_leave_balance", "contains": ["7"]},
    {"industry": "hr", "ask": "How many casual leaves does the policy give per year?", "tool": "search_documents", "contains": ["12"]},
    {"industry": "insurance", "ask": "What is the status of claim CL5001?", "tool": "get_claim_status", "contains": ["surveyor"]},
    {"industry": "insurance", "ask": "How much No Claim Bonus can I get after 5 claim-free years?", "tool": "search_documents", "contains": ["50%"]},
]


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=4.0)
    args = parser.parse_args()

    settings = Settings()
    model = create_chat_model(settings)
    industries = load_industries(settings.industries_dir)
    retriever = Retriever(settings, create_embedder(settings)) if settings.index_dir.exists() else None
    db = Path(tempfile.mkdtemp()) / "eval.db"
    print(f"\n{len(SCENARIOS)} agent scenarios, AI = {settings.llm_provider}\n")

    right_tool = success = 0
    turns = []
    for i, s in enumerate(SCENARIOS, 1):
        if i > 1:
            await asyncio.sleep(args.delay)
        ctx = ToolContext(s["industry"], retriever, db)
        start = time.perf_counter()
        try:
            result = await run_agent(model, industries[s["industry"]], [{"role": "user", "content": s["ask"]}], ctx, settings.llm_provider)
            if result.pending:  # approve automatically in the test, like a human clicking Approve
                await asyncio.sleep(args.delay / 2)
                waited_for = result.pending.queue[0].name
                result = await decide(model, industries, result.pending.id, True, lambda ind: ToolContext(ind, retriever, db), settings.llm_provider)
            else:
                waited_for = None
            used = [st.tool for st in result.steps]
            reply = result.reply
        except LLMError as e:
            used, reply, waited_for = [], f"error: {e.user_message}", None
        ms = int((time.perf_counter() - start) * 1000)

        tool_ok = (s["tool"] in used) if s["tool"] else (not used)
        approval_ok = (waited_for == s["tool"]) if s.get("approval") else True
        text_ok = all(c.lower() in reply.lower() for c in s["contains"])
        ok = tool_ok and approval_ok and text_ok
        right_tool += tool_ok
        success += ok
        turns.append(ms)
        print(f"{'✅' if ok else '❌'} {i:>2}. [{s['industry']}] {s['ask'][:60]}")
        print(f"       tools: {used or '-'}{'  (approved)' if waited_for else ''}  | {ms} ms")
        if not ok:
            print(f"       expected tool {s['tool']}, must contain {s['contains']}\n       reply: {reply[:200]}")

    PENDING.clear()
    n = len(SCENARIOS)
    print(f"\n=========== RESULT ===========\nright tool chosen   {100 * right_tool / n:.0f}%\n"
          f"task success        {100 * success / n:.0f}%\navg time            {sum(turns) // n} ms")


if __name__ == "__main__":
    asyncio.run(main())
