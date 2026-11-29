"""Build the RAG index: company files -> chunks -> embeddings -> data/index/<industry>.json

Run again whenever you add or change a file in data/<industry>/.

    python -m scripts.build_index
"""

import asyncio
import sys

from app.config import BASE_DIR, Settings
from app.industries import load_industries
from app.rag import build_index, create_embedder


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # so Windows can print emoji
    settings = Settings()
    embedder = create_embedder(settings)
    print(f"Embedding model: {embedder.name}\n")

    for industry_id in load_industries(settings.industries_dir):
        index = await build_index(industry_id, settings, embedder)
        path = settings.index_dir / f"{industry_id}.json"
        index.save(path)
        files = sorted({c.source for c in index.chunks})
        print(f"📚 {industry_id:<10} {len(files)} files -> {len(index.chunks)} chunks -> {path.relative_to(BASE_DIR)}")
        for c in index.chunks:
            print(f"     - {c.source} > {c.section}")

    print("\nDone ✅  Restart the app to use the new index.")


if __name__ == "__main__":
    asyncio.run(main())
