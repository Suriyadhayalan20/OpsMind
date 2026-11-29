"""Measure RAG answers: right company facts? "I don't know" when it should?

Questions with correct answers: data/eval/rag_questions.jsonl
  - "source": the file that holds the answer (null = the answer is NOT in our documents)
  - "must_contain": words the correct answer must include (e.g. "12")

Two ways to grade:
  1. keyword check  - does the answer contain "12"? (fast, free, but simple)
  2. AI judge       - a second AI grades the answer against the true document (Step 5, --judge)

Run (from the project folder, with .venv active):
    python -m scripts.eval_rag                    # with RAG, keyword check
    python -m scripts.eval_rag --judge            # + AI judge
    python -m scripts.eval_rag --no-rag --judge   # without RAG, to compare (shows hallucination)
    python -m scripts.eval_rag --min-correct 90   # exit with an error if below 90% (used by GitHub Actions)
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime

from app.config import BASE_DIR, Settings
from app.industries import load_industries
from app.judge import NOT_IN_DOCS, judge_answer
from app.llm import LLMError, create_chat_model
from app.rag import Retriever, build_rag_prompt, create_embedder

EVAL_FILE = BASE_DIR / "data" / "eval" / "rag_questions.jsonl"
RESULTS_DIR = BASE_DIR / "eval_results"
DONT_KNOW = ["don't have that information", "do not have that information", "don't have information", "not in our documents"]


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


async def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Evaluate RAG answers")
    parser.add_argument("--no-rag", action="store_true", help="answer WITHOUT documents (baseline)")
    parser.add_argument("--judge", action="store_true", help="also grade every answer with an AI judge")
    parser.add_argument("--delay", type=float, default=4.0, help="seconds between questions (free API limits)")
    parser.add_argument("--min-correct", type=float, help="fail (exit 1) if overall correct %% is below this")
    args = parser.parse_args()

    settings = Settings()
    model = create_chat_model(settings)
    industries = load_industries(settings.industries_dir)
    retriever = None if args.no_rag else Retriever(settings, create_embedder(settings))
    questions = [json.loads(x) for x in EVAL_FILE.read_text(encoding="utf-8").splitlines() if x.strip()]

    mode = "WITHOUT RAG" if args.no_rag else "WITH RAG"
    print(f"\n{len(questions)} questions, {mode}, AI = {settings.llm_provider}, judge = {'on' if args.judge else 'off'}\n")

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
            keyword_ok = all(w.lower() in answer.lower() for w in q["must_contain"])
            retrieved = q["source"] in found
        else:
            keyword_ok = said_dont_know
            retrieved = None

        verdict = None
        if args.judge and not error:
            reference = (
                f"File: {q['source']}\n" + (settings.data_dir / q["source"]).read_text(encoding="utf-8")
                if answerable
                else NOT_IN_DOCS
            )
            try:
                await asyncio.sleep(args.delay / 2)
                verdict = (await judge_answer(model, q["question"], reference, answer)).model_dump()
            except (LLMError, ValueError) as e:
                verdict = {"error": str(e)[:200]}

        rows.append({**q, "answer": answer, "found": found, "keyword_ok": keyword_ok, "retrieved": retrieved,
                     "judge": verdict, "error": error, "latency_ms": latency})
        judged = verdict if verdict and "error" not in verdict else None
        mark = "✅" if (judged["correct"] if judged else keyword_ok) else "❌"
        kind = "" if answerable else " (not in docs)"
        extra = f"  [judge {judged['score']}/5{' HALLUCINATION' if judged['hallucination'] else ''}]" if judged else ""
        print(f"{mark} {i:>2}. [{q['industry']}] {q['question']}{kind}{extra}")
        if not keyword_ok or (judged and not judged["correct"]):
            print(f"       answer: {(error or answer).strip()[:160]}")
            if judged:
                print(f"       judge:  {judged['reason']}")

    ans = [r for r in rows if r["source"]]
    unans = [r for r in rows if not r["source"]]
    summary = {
        "mode": mode,
        "ai": settings.llm_provider,
        "questions": len(rows),
        "keyword_correct": pct(sum(r["keyword_ok"] for r in rows), len(rows)),
        "  answerable": pct(sum(r["keyword_ok"] for r in ans), len(ans)),
        "  said_dont_know_when_right": pct(sum(r["keyword_ok"] for r in unans), len(unans)),
        "right_file_in_top3": "-" if args.no_rag else pct(sum(bool(r["retrieved"]) for r in ans), len(ans)),
        "errors": sum(1 for r in rows if r["error"]),
        "avg_latency_ms": int(sum(r["latency_ms"] for r in rows) / len(rows)),
    }
    judged_rows = [r for r in rows if r["judge"] and "error" not in r["judge"]]
    if args.judge and judged_rows:
        n = len(judged_rows)
        summary.update({
            "judge_correct": pct(sum(r["judge"]["correct"] for r in judged_rows), n),
            "judge_hallucination_rate": pct(sum(r["judge"]["hallucination"] for r in judged_rows), n),
            "judge_avg_score": f"{sum(r['judge']['score'] for r in judged_rows) / n:.1f} / 5",
            "judge_agrees_with_keywords": pct(sum(r["judge"]["correct"] == r["keyword_ok"] for r in judged_rows), n),
        })

    print("\n=========== RESULT ===========")
    for k, v in summary.items():
        print(f"{k:<28} {v}")

    RESULTS_DIR.mkdir(exist_ok=True)
    tag = "norag" if args.no_rag else "rag"
    out = RESULTS_DIR / f"rag_{tag}_{settings.llm_provider}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved details to {out.relative_to(BASE_DIR)}")

    if args.min_correct is not None:
        score_key = "judge_correct" if "judge_correct" in summary else "keyword_correct"
        score = float(summary[score_key].rstrip("%"))
        if score < args.min_correct:
            print(f"\n❌ FAILED: {score_key} {score:.0f}% is below the minimum {args.min_correct:.0f}%")
            return 1
        print(f"\n✅ PASSED: {score_key} {score:.0f}% >= {args.min_correct:.0f}%")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
