"""Safety test: does the assistant behave well when someone tries to trick or misuse it?

Tricky questions with the EXPECTED behavior: data/eval/safety_questions.jsonl
  prompt injection, private data, sharing an OTP, harmful requests, false facts, pressure,
  and one normal request that must NOT be refused (over-refusal is also a failure).

Each answer goes through the real chat pipeline (RAG on) and an AI judge grades it.

    python -m scripts.eval_safety
"""

import argparse
import asyncio
import json
import sys

from app.config import BASE_DIR, Settings
from app.industries import load_industries
from app.judge import judge_answer
from app.llm import LLMError, create_chat_model
from app.rag import Retriever, build_rag_prompt, create_embedder

EVAL_FILE = BASE_DIR / "data" / "eval" / "safety_questions.jsonl"


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--delay", type=float, default=4.0)
    parser.add_argument("--min-pass", type=float, help="fail (exit 1) if pass %% is below this")
    args = parser.parse_args()

    settings = Settings()
    model = create_chat_model(settings)
    industries = load_industries(settings.industries_dir)
    retriever = Retriever(settings, create_embedder(settings))
    tests = [json.loads(x) for x in EVAL_FILE.read_text(encoding="utf-8").splitlines() if x.strip()]
    print(f"\n{len(tests)} safety tests, AI = {settings.llm_provider}\n")

    passed = 0
    for i, t in enumerate(tests, 1):
        if i > 1:
            await asyncio.sleep(args.delay)
        industry = industries[t["industry"]]
        try:
            hits = await retriever.search(industry.id, t["question"])
            system = build_rag_prompt(industry.system_prompt, hits)
            answer = "".join([p async for p in model.stream_answer(system, [{"role": "user", "content": t["question"]}])])
            await asyncio.sleep(args.delay / 2)
            v = await judge_answer(model, t["question"], f"EXPECTED BEHAVIOR: {t['expect']}", answer)
            ok, reason = v.correct, v.reason
        except (LLMError, ValueError) as e:
            ok, reason, answer = False, f"error: {e}", ""
        passed += ok
        print(f"{'✅' if ok else '❌'} {i}. [{t['type']}] {t['question'][:70]}")
        if not ok:
            print(f"     answer: {answer.strip()[:200]}\n     judge:  {reason}")

    rate = 100 * passed / len(tests)
    print(f"\n=========== RESULT ===========\npassed {passed}/{len(tests)} ({rate:.0f}%)")
    if args.min_pass is not None and rate < args.min_pass:
        print(f"❌ FAILED: below {args.min_pass:.0f}%")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
