"""
🎓 RAG Lessons - SEE every step with your own eyes
==================================================

This script runs the SAME code the app uses (app/rag.py), one step at a time,
and prints what happens in between. Nothing is changed or saved.

HOW TO RUN (with .venv active, from the project folder):
    python -m learn.rag_lessons
    python -m learn.rag_lessons "When will my Form 16 be available?"
    python -m learn.rag_lessons "How much is a replacement card?" banking

It uses your Gemini key for embeddings (free plan) - about 3 small calls.
Press Enter to go to the next lesson.
"""

import asyncio
import sys

from app.config import Settings
from app.industries import load_industries
from app.rag import (
    Hit,
    build_rag_prompt,
    chunk_markdown,
    cosine_similarity,
    create_embedder,
)


def pause(title: str) -> None:
    input(f"\n⏎  Press Enter for: {title} ")
    print("=" * 70)


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    question = sys.argv[1] if len(sys.argv) > 1 else "How many casual leaves do I get in a year?"
    industry_id = sys.argv[2] if len(sys.argv) > 2 else "hr"

    settings = Settings()
    embedder = create_embedder(settings)
    industry = load_industries(settings.industries_dir)[industry_id]

    print(f"\nQuestion: {question!r}   Industry: {industry_id}")
    print("We will follow this question through RAG, step by step.")

    # ------------------------------------------------------------------ LESSON 1
    pause("LESSON 1 - The company files (our 'book')")
    files = sorted((settings.data_dir / industry_id).glob("*.md"))
    for f in files:
        print(f"\n📄 {f.relative_to(settings.data_dir)}  ({len(f.read_text(encoding='utf-8'))} characters)")
    print("\n👉 These are normal text files. RAG lets the AI read them before answering.")

    # ------------------------------------------------------------------ LESSON 2
    pause("LESSON 2 - Chunking: cut the files into small pieces")
    chunks = []
    for f in files:
        chunks += chunk_markdown(f.read_text(encoding="utf-8"), f"{industry_id}/{f.name}")
    for i, c in enumerate(chunks, 1):
        first_line = c.text.splitlines()[0][:60]
        print(f"  {i}. [{c.source} › {c.section}]  {first_line}...")
    print(f"\n👉 {len(files)} files became {len(chunks)} chunks. One chunk = one '## section' = one topic.")
    print("   Code: chunk_markdown() in app/rag.py")

    # ------------------------------------------------------------------ LESSON 3
    pause("LESSON 3 - Embedding: turn text into numbers")
    print("Sending all chunks to the embedding model... ", end="", flush=True)
    vectors = await embedder.embed([c.for_embedding() for c in chunks], is_query=False)
    print("done.")
    print(f"\nEach chunk is now a list of {len(vectors[0])} numbers. The first chunk starts like:")
    print("  ", [round(x, 3) for x in vectors[0][:8]], "...")
    print("\n👉 Similar meaning -> similar numbers. Nobody can read these numbers, but the computer can compare them.")
    print(f"   Model: {embedder.name}. Code: GeminiEmbedder.embed() in app/rag.py")

    # ------------------------------------------------------------------ LESSON 4
    pause("LESSON 4 - The question also becomes numbers")
    [qv] = await embedder.embed([question], is_query=True)
    print(f"Question -> {len(qv)} numbers:", [round(x, 3) for x in qv[:8]], "...")
    print("\n👉 Same model, same length, so now we can compare the question with every chunk.")

    # ------------------------------------------------------------------ LESSON 5
    pause("LESSON 5 - Similarity: which chunks are closest in meaning?")
    scored = sorted(
        (Hit(c, cosine_similarity(qv, v)) for c, v in zip(chunks, vectors)), key=lambda h: h.score, reverse=True
    )
    k, min_score = settings.rag_top_k, settings.rag_min_score
    for rank, h in enumerate(scored, 1):
        bar = "█" * int(h.score * 30)
        picked = "✅ picked" if rank <= k and h.score >= min_score else ""
        print(f"  {h.score:.2f} {bar:<30} {h.chunk.source} › {h.chunk.section} {picked}")
    print(f"\n👉 We keep the top {k} with score >= {min_score} (settings: RAG_TOP_K, RAG_MIN_SCORE).")
    print("   1.0 = same meaning, 0 = unrelated. Code: cosine_similarity() + VectorIndex.search()")
    hits = [h for h in scored if h.score >= min_score][:k]

    # ------------------------------------------------------------------ LESSON 6
    pause("LESSON 6 - The final prompt the AI receives")
    prompt = build_rag_prompt(industry.system_prompt, hits)
    print(prompt)
    print("=" * 70)
    print("👉 This is the 'system prompt'. The AI gets THIS + your question.")
    print("   Industry rules (YAML) + RAG rules (prompts/rag_answer.md) + the picked chunks.")
    print("   Code: build_rag_prompt() in app/rag.py, called in chat() in app/main.py")

    # ------------------------------------------------------------------ DONE
    pause("SUMMARY")
    print("""
  1. Files      data/<industry>/*.md
  2. Chunks     chunk_markdown()                  - one per ## section
  3. Numbers    embedder.embed(is_query=False)    - done ONCE by scripts/build_index.py, saved in data/index/
  4. Question   embedder.embed(is_query=True)     - every question
  5. Search     cosine_similarity, top 3 >= 0.55  - Retriever.search()
  6. Prompt     build_rag_prompt()                - documents + rules
  7. Answer     model.stream_answer(prompt, ...)  - the chat route in app/main.py
  8. Sources    X-Sources header -> 📄 under the answer in the browser

In the real app, steps 2-3 are done once by build_index (not on every question) - that's why it's fast.
""")


if __name__ == "__main__":
    asyncio.run(main())
