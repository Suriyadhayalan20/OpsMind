"""Step 3: RAG (Retrieval-Augmented Generation).

The idea: before the AI answers, FIND the right part of the company files and
GIVE it to the AI. Like an open-book exam. 📖

Two phases:

1. INDEXING (once, offline)  ->  python -m scripts.build_index
     company file  ->  cut into pieces (chunks)  ->  each piece to numbers (embedding)  ->  save

2. RETRIEVAL (every question)
     question  ->  to numbers  ->  find the closest pieces (cosine similarity)
               ->  put them in the prompt  ->  AI answers + shows the source
"""

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

import httpx

from app.config import BASE_DIR, Settings
from app.llm import LLMError

RAG_PROMPT_FILE = BASE_DIR / "prompts" / "rag_answer.md"


# =============================================================================
# 1. CHUNKING - cut a document into small pieces
# =============================================================================
@dataclass
class Chunk:
    source: str  # e.g. "hr/leave_policy.md"
    title: str  # the document's "# Title"
    section: str  # the "## Section" heading
    text: str  # the section's content

    def for_embedding(self) -> str:
        """Text we turn into numbers. Title + section help the meaning ("Leave Policy > Notice period")."""
        return f"{self.title} > {self.section}\n{self.text}"


def chunk_markdown(markdown: str, source: str, max_chars: int = 1200) -> list[Chunk]:
    """Cut a Markdown file into one chunk per "## " section.

    Why by section? A section is about ONE topic, so a search hit gives the AI
    the whole rule, not half a sentence. Very long sections are cut further.
    """
    title = source
    chunks: list[Chunk] = []
    section, lines = "", []

    def flush() -> None:
        text = "\n".join(lines).strip()
        if not text:
            return
        # Long section? Cut it at paragraph breaks so each piece stays small.
        piece = ""
        for para in text.split("\n\n"):
            if piece and len(piece) + len(para) > max_chars:
                chunks.append(Chunk(source, title, section or title, piece.strip()))
                piece = ""
            piece += para + "\n\n"
        if piece.strip():
            chunks.append(Chunk(source, title, section or title, piece.strip()))

    for line in markdown.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            section, lines = line[3:].strip(), []
        else:
            lines.append(line)
    flush()
    return chunks


# =============================================================================
# 2. EMBEDDINGS - turn text into a list of numbers that captures its MEANING
# =============================================================================
class Embedder(Protocol):
    name: str

    async def embed(self, texts: list[str], is_query: bool) -> list[list[float]]: ...


class GeminiEmbedder:
    """Google's embedding model (free plan). Docs and questions use different "task types"
    so Google can make question-numbers that match answer-numbers better."""

    base_url = "https://generativelanguage.googleapis.com"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.model = settings.gemini_embedding_model
        self.name = f"gemini/{self.model}/{settings.embedding_dims}"
        self.transport = transport

    async def embed(self, texts: list[str], is_query: bool) -> list[list[float]]:
        key = self.settings.gemini_api_key
        if not key:
            raise LLMError("No Gemini API key found. Add GEMINI_API_KEY to .env")
        task = "RETRIEVAL_QUERY" if is_query else "RETRIEVAL_DOCUMENT"
        vectors: list[list[float]] = []
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, timeout=httpx.Timeout(60.0, connect=10.0), transport=self.transport
            ) as client:
                for start in range(0, len(texts), 100):  # Gemini accepts max 100 texts per call
                    batch = texts[start : start + 100]
                    body = {
                        "requests": [
                            {
                                "model": f"models/{self.model}",
                                "content": {"parts": [{"text": t}]},
                                "taskType": task,
                                "outputDimensionality": self.settings.embedding_dims,
                            }
                            for t in batch
                        ]
                    }
                    response = await client.post(
                        f"/v1beta/models/{self.model}:batchEmbedContents",
                        json=body,
                        headers={"x-goog-api-key": key},
                    )
                    if response.status_code == 429:
                        raise LLMError("Gemini free limit reached. Wait a minute and try again.")
                    if response.status_code != 200:
                        raise LLMError(f"Gemini embedding error ({response.status_code}).")
                    vectors += [e["values"] for e in response.json()["embeddings"]]
        except httpx.ConnectError:
            raise LLMError("Could not reach Gemini. Check your internet.") from None
        except httpx.TimeoutException:
            raise LLMError("Gemini embedding took too long. Please try again.") from None
        return vectors


class OllamaEmbedder:
    """Free local embeddings. First run:  ollama pull nomic-embed-text"""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.model = settings.ollama_embedding_model
        self.name = f"ollama/{self.model}"
        self.transport = transport

    async def embed(self, texts: list[str], is_query: bool) -> list[list[float]]:
        # nomic-embed-text was trained with these prefixes; they improve search quality.
        prefix = "search_query: " if is_query else "search_document: "
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.ollama_url, timeout=httpx.Timeout(300.0, connect=5.0), transport=self.transport
            ) as client:
                response = await client.post(
                    "/api/embed", json={"model": self.model, "input": [prefix + t for t in texts]}
                )
        except httpx.ConnectError:
            raise LLMError("Ollama is not running. Open the Ollama app, or run:  ollama serve") from None
        if response.status_code == 404:
            raise LLMError(f"Model '{self.model}' is not downloaded. Run:  ollama pull {self.model}")
        if response.status_code != 200:
            raise LLMError(f"Ollama embedding error ({response.status_code}).")
        return response.json()["embeddings"]


def create_embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "ollama":
        return OllamaEmbedder(settings)
    return GeminiEmbedder(settings)


# =============================================================================
# 3. SIMILARITY - how close are two meanings?
# =============================================================================
def cosine_similarity(a: list[float], b: list[float]) -> float:
    """1.0 = same direction (same meaning), 0 = unrelated.

    Think of each embedding as an arrow. Cosine similarity measures the angle
    between two arrows: small angle = similar meaning.
    """
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


# =============================================================================
# 4. THE INDEX - our tiny "vector database" (one JSON file per industry)
# =============================================================================
@dataclass
class Hit:
    chunk: Chunk
    score: float


class VectorIndex:
    """Stores chunks + their embeddings, and finds the closest ones to a question.

    A real vector database (pgvector, Qdrant, Pinecone) does the same job,
    but fast for millions of chunks. For a few dozen chunks, a loop is fine.
    """

    def __init__(self, embedder_name: str, chunks: list[Chunk], vectors: list[list[float]]):
        self.embedder_name = embedder_name
        self.chunks = chunks
        self.vectors = vectors

    def search(self, query_vector: list[float], top_k: int, min_score: float) -> list[Hit]:
        hits = [Hit(c, cosine_similarity(query_vector, v)) for c, v in zip(self.chunks, self.vectors)]
        hits = [h for h in hits if h.score >= min_score]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "embedder": self.embedder_name,
            "items": [{**asdict(c), "vector": v} for c, v in zip(self.chunks, self.vectors)],
        }
        path.write_text(json.dumps(data), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "VectorIndex":
        data = json.loads(path.read_text(encoding="utf-8"))
        chunks = [Chunk(i["source"], i["title"], i["section"], i["text"]) for i in data["items"]]
        return cls(data["embedder"], chunks, [i["vector"] for i in data["items"]])


async def build_index(industry_id: str, settings: Settings, embedder: Embedder) -> VectorIndex:
    """Read data/<industry>/*.md -> chunks -> embeddings -> index."""
    chunks: list[Chunk] = []
    for path in sorted((settings.data_dir / industry_id).glob("*.md")):
        source = f"{industry_id}/{path.name}"
        chunks += chunk_markdown(path.read_text(encoding="utf-8"), source)
    vectors = await embedder.embed([c.for_embedding() for c in chunks], is_query=False) if chunks else []
    return VectorIndex(embedder.name, chunks, vectors)


# =============================================================================
# 5. RETRIEVER - used by the chat on every question
# =============================================================================
class Retriever:
    def __init__(self, settings: Settings, embedder: Embedder):
        self.settings = settings
        self.embedder = embedder
        self._indexes: dict[str, VectorIndex | None] = {}

    def index_for(self, industry_id: str) -> VectorIndex | None:
        if industry_id not in self._indexes:
            path = self.settings.index_dir / f"{industry_id}.json"
            index = VectorIndex.load(path) if path.exists() else None
            if index and index.embedder_name != self.embedder.name:
                # Numbers from two different models can't be compared. Rebuild needed.
                raise LLMError(
                    f"The '{industry_id}' index was built with {index.embedder_name}, "
                    f"but the app now uses {self.embedder.name}. Run:  python -m scripts.build_index"
                )
            self._indexes[industry_id] = index
        return self._indexes[industry_id]

    async def search(self, industry_id: str, question: str) -> list[Hit]:
        index = self.index_for(industry_id)
        if index is None or not index.chunks:
            return []
        [query_vector] = await self.embedder.embed([question], is_query=True)
        return index.search(query_vector, self.settings.rag_top_k, self.settings.rag_min_score)


# =============================================================================
# 6. THE PROMPT - give the found pieces to the AI, with rules
# =============================================================================
def build_rag_prompt(industry_prompt: str, hits: list[Hit]) -> str:
    if hits:
        docs = "\n".join(
            f'<document source="{h.chunk.source}" section="{h.chunk.section}">\n{h.chunk.text}\n</document>'
            for h in hits
        )
    else:
        docs = "(No matching company documents were found for this question.)"
    template = RAG_PROMPT_FILE.read_text(encoding="utf-8")
    return template.replace("{{industry_prompt}}", industry_prompt.strip()).replace("{{documents}}", docs)
