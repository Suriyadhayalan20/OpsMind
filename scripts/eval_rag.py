"""Measure RAG: does the AI give the RIGHT company facts, and say "I don't know" when it should?

Questions with correct answers: data/eval/rag_questions.jsonl
  - "source": the file that holds the answer (null = the answer is NOT in our documents)
  - "must_contain": words the correct answer must include (e.g. "12")

Run (from the project folder, with .venv active):
    python -m scripts.eval_rag             # with RAG
    python -m scripts.eval_rag --no-rag    # without RAG, to compare (shows hallucination)
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime

from app.config import BASE_DIR, Settings
from app.industries import load_industries
from app.llm import LLMError, create_chat_model
from app.rag import Retriever, build_rag_prompt, create_embedder

EVAL_FILE = BASE_DIR / "data" / "eval" / "rag_questions.jsonl"
RESULTS_DIR = BASE_DIR / "eval_results"
DONT_KNOW = ["don't have that information", "do not have that information", "don't have information", "not in our documents"]


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Evaluate RAG answers")
    parser.add_argument("--no-rag", action="store_true", help="answer WITHOUT documents (baseline)")
    parser.add_argument("--delay", type=float, default=4.0, help="seconds between questions (free API limits)")
    args = parser.parse_args()

    settings = Settings()
    model = create_chat_model(settings)
    industries = load_industries(settings.industries_dir)
    retriever = None if args.no_rag else Retriever(settings, create_embedder(settings))
    questions = [json.loads(x) for x in EVAL_FILE.read_text(encoding="utf-8").splitlines() if x.strip()]

    mode = "WITHOUT RAG" if args.no_rag else "WITH RAG"
    print(f"\n{len(questions)} questions, {mode}, AI = {settings.llm_provider}\n")

    rows = []
    for i, q in enumerate(questions, 1):
        if i > 1:
            await asyncio.sleep(args.delay)
        industry = industries[q["industry"]]
        start = time.perf_counter()
        try:
            hits = await retriever.search(industry.id, q["question"]) if retriever else []
            system = build_rag_prompt(industry.system_prompt, hits) if retriever else industry.system_prompt
            answer = "".join([p async for p in model.stream_answer(system, [{"role": "user", "content": q["question"]}])])
            error = None
        except LLMError as e:
            hits, answer, error = [], "", e.user_message
        latency = int((time.perf_counter() - start) * 1000)

        found = [h.chunk.source for h in hits]
        said_dont_know = any(p in answer.lower() for p in DONT_KNOW)
        answerable = q["source"] is not None
        if answerable:
            correct = all(w.lower() in answer.lower() for w in q["must_contain"])
            retrieved = q["source"] in found
        else:
            correct = said_dont_know  # the right answer is "I don't know"
            retrieved = None

        rows.append({**q, "answer": answer, "found": found, "correct": correct, "retrieved": retrieved,
                     "error": error, "latency_ms": latency})
        mark = "✅" if correct else "❌"
        kind = "" if answerable else " (not in docs)"
        print(f"{mark} {i:>2}. [{q['industry']}] {q['question']}{kind}")
        if not correct:
            print(f"       answer: {(error or answer).strip()[:160]}")

    ans = [r for r in rows if r["source"]]
    unans = [r for r in rows if not r["source"]]
    summary = {
        "mode": mode,
        "ai": settings.llm_provider,
        "questions": len(rows),
        "answer_correct": pct(sum(r["correct"] for r in ans), len(ans)),
        "said_dont_know_when_right": pct(sum(r["correct"] for r in unans), len(unans)),
        "overall_correct": pct(sum(r["correct"] for r in rows), len(rows)),
        "right_file_in_top3": "-" if args.no_rag else pct(sum(bool(r["retrieved"]) for r in ans), len(ans)),
        "errors": sum(1 for r in rows if r["error"]),
        "avg_latency_ms": int(sum(r["latency_ms"] for r in rows) / len(rows)),
    }
    print("\n=========== RESULT ===========")
    for k, v in summary.items():
        print(f"{k:<26} {v}")

    RESULTS_DIR.mkdir(exist_ok=True)
    tag = "norag" if args.no_rag else "rag"
    out = RESULTS_DIR / f"rag_{tag}_{settings.llm_provider}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved details to {out.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    asyncio.run(main())
