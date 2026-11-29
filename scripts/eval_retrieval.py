"""Measure SEARCH quality only: is the right chunk found, and how high?

For each question in data/eval/retrieval_questions.jsonl we know the right file + section.
We rank ALL chunks and check where the right one lands:
  - hit@1 : right chunk is #1
  - hit@3 : right chunk is in the top 3 (what the AI gets)
  - MRR   : average of 1/position (1.0 = always first, 0.5 = usually second)

We compare 4 setups:
  vector            - Step 3 (meaning only)
  hybrid            - meaning + keywords (BM25), fused with RRF
  vector + rewrite  - follow-up questions rewritten first
  hybrid + rewrite  - Step 4

Run (index must be built first):
    python -m scripts.eval_retrieval
    python -m scripts.eval_retrieval --no-rewrite   # skip the AI rewrite calls
"""

import argparse
import asyncio
import json
import sys
from collections import defaultdict

from app.config import BASE_DIR, Settings
from app.llm import create_chat_model
from app.rag import VectorIndex, cosine_similarity, create_embedder, reciprocal_rank_fusion, rewrite_query

EVAL_FILE = BASE_DIR / "data" / "eval" / "retrieval_questions.jsonl"
TYPES = ["direct", "paraphrase", "keyword", "followup"]


def rank_of(target: tuple[str, str], order: list[int], index: VectorIndex) -> int:
    for pos, i in enumerate(order, 1):
        c = index.chunks[i]
        if (c.source, c.section) == target:
            return pos
    return 999


def rankings(index: VectorIndex, query: str, qv: list[float]) -> dict[str, list[int]]:
    cos = [cosine_similarity(qv, v) for v in index.vectors]
    kw = index.bm25.scores(query)
    by_meaning = sorted(range(len(cos)), key=lambda i: cos[i], reverse=True)
    by_keywords = [i for i in sorted(range(len(kw)), key=lambda i: kw[i], reverse=True) if kw[i] > 0]
    fused = reciprocal_rank_fusion([by_meaning, by_keywords])
    by_hybrid = sorted(range(len(cos)), key=lambda i: fused.get(i, 0), reverse=True)
    return {"vector": by_meaning, "hybrid": by_hybrid}


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-rewrite", action="store_true", help="don't call the AI to rewrite follow-ups")
    args = parser.parse_args()

    settings = Settings()
    embedder = create_embedder(settings)
    model = create_chat_model(settings)
    questions = [json.loads(x) for x in EVAL_FILE.read_text(encoding="utf-8").splitlines() if x.strip()]
    indexes = {q["industry"]: VectorIndex.load(settings.index_dir / f"{q['industry']}.json") for q in questions}
    total_chunks = sum(len(i.chunks) for i in indexes.values())
    print(f"\n{len(questions)} questions, {total_chunks} chunks in {len(indexes)} industries, embeddings: {embedder.name}\n")

    # 1. Rewrite follow-up questions (the only AI calls)
    rewritten = []
    for q in questions:
        if q.get("history") and not args.no_rewrite:
            new = await rewrite_query(model, q["history"] + [{"role": "user", "content": q["question"]}])
            print(f"✏️  {q['question']!r}\n    -> {new!r}")
            rewritten.append(new)
            await asyncio.sleep(2)  # free plan limits
        else:
            rewritten.append(q["question"])

    # 2. Embed all queries in ONE call
    texts = [q["question"] for q in questions] + rewritten
    vectors = await embedder.embed(texts, is_query=True)
    raw_vecs, new_vecs = vectors[: len(questions)], vectors[len(questions) :]

    # 3. Rank and score
    setups = ["vector", "hybrid", "vector + rewrite", "hybrid + rewrite"]
    ranks: dict[str, list[tuple[str, int]]] = defaultdict(list)
    misses = []
    for q, raw_q, raw_v, new_q, new_v in zip(questions, texts, raw_vecs, rewritten, new_vecs):
        index = indexes[q["industry"]]
        target = (q["source"], q["section"])
        plain = rankings(index, raw_q, raw_v)
        rewr = rankings(index, new_q, new_v)
        for setup, order in [("vector", plain["vector"]), ("hybrid", plain["hybrid"]),
                             ("vector + rewrite", rewr["vector"]), ("hybrid + rewrite", rewr["hybrid"])]:
            r = rank_of(target, order, index)
            ranks[setup].append((q["type"], r))
            if setup == "hybrid + rewrite" and r > 3:
                top = index.chunks[order[0]]
                misses.append(f"   [{q['type']}] {q['question']!r}: right chunk at #{r}, #1 was {top.source} › {top.section}")

    def stats(rows: list[tuple[str, int]]) -> tuple[str, str, str]:
        n = len(rows)
        h1 = sum(r == 1 for _, r in rows) / n
        h3 = sum(r <= 3 for _, r in rows) / n
        mrr = sum(1 / r for _, r in rows) / n
        return f"{h1:.0%}", f"{h3:.0%}", f"{mrr:.2f}"

    print("\n=========== hit@3 by question type (right chunk in the top 3) ===========")
    print(f"{'setup':<18}" + "".join(f"{t:>12}" for t in TYPES) + f"{'ALL':>8}")
    for s in setups:
        cells = [stats([x for x in ranks[s] if x[0] == t])[1] for t in TYPES]
        print(f"{s:<18}" + "".join(f"{c:>12}" for c in cells) + f"{stats(ranks[s])[1]:>8}")

    print("\n=========== overall ===========")
    print(f"{'setup':<18}{'hit@1':>8}{'hit@3':>8}{'MRR':>8}")
    for s in setups:
        h1, h3, mrr = stats(ranks[s])
        print(f"{s:<18}{h1:>8}{h3:>8}{mrr:>8}")

    if misses:
        print("\nStill missed by hybrid + rewrite:")
        print("\n".join(misses))


if __name__ == "__main__":
    asyncio.run(main())
