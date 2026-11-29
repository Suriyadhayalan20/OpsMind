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

import asyncio
import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

import httpx

from app.config import BASE_DIR, Settings
from app.llm import ChatModel, LLMError

RAG_PROMPT_FILE = BASE_DIR / "prompts" / "rag_answer.md"
REWRITE_PROMPT_FILE = BASE_DIR / "prompts" / "rewrite_query.md"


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
    retry_wait_scale = 1.0  # tests set 0 so they don't wait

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
                    # Free plan: "busy" (503) / "too many requests" (429) -> wait and retry (backoff).
                    for wait in [5, 15, None]:
                        response = await client.post(
                            f"/v1beta/models/{self.model}:batchEmbedContents",
                            json=body,
                            headers={"x-goog-api-key": key},
                        )
                        if response.status_code not in (429, 503) or wait is None:
                            break
                        await asyncio.sleep(wait * self.retry_wait_scale)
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
# 3b. KEYWORD SEARCH (BM25) - Step 4
# =============================================================================
# Embeddings are great at MEANING ("lost wallet" ~ "block stolen card"),
# but can miss exact WORDS like codes and names ("NEFT", "Form 16", "NCB").
# BM25 is the classic keyword search used by search engines for decades.
STOPWORDS = set(
    "a an the is are am was were be to of in on at for and or but if it my me i you your we our "
    "do does did can could how what when where which who why will would should with from by about "
    "this that these those there have has had any some not no yes so as up".split()
)


def tokenize(text: str) -> list[str]:
    """Lowercase words, keep things like "comp-off" and "form 16" parts, drop common words."""
    return [w for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower()) if w not in STOPWORDS]


class BM25:
    """Score = how often the question's words appear in a chunk,
    with RARE words counting more ("neft" matters more than "account"),
    and long chunks not winning just because they are long."""

    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(d)) for d in documents]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg_len = (sum(self.lengths) / len(self.lengths)) if self.docs else 0
        n = len(self.docs)
        df = Counter(word for d in self.docs for word in d)  # in how many chunks each word appears
        self.idf = {w: math.log((n - f + 0.5) / (f + 0.5) + 1) for w, f in df.items()}

    def scores(self, query: str) -> list[float]:
        words = tokenize(query)
        result = []
        for doc, length in zip(self.docs, self.lengths):
            s = 0.0
            for w in words:
                tf = doc.get(w, 0)
                if tf:
                    s += self.idf[w] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self.avg_len))
            result.append(s)
        return result


def reciprocal_rank_fusion(rankings: list[list[int]], k: int = 60) -> dict[int, float]:
    """Combine several ranked lists into one. Each list gives points: 1 / (k + position).
    A chunk that is high in BOTH lists wins. We don't need to compare
    cosine scores with BM25 scores (different scales) - only positions."""
    fused: dict[int, float] = {}
    for ranking in rankings:
        for position, idx in enumerate(ranking, start=1):
            fused[idx] = fused.get(idx, 0.0) + 1 / (k + position)
    return fused


# =============================================================================
# 4. THE INDEX - our tiny "vector database" (one JSON file per industry)
# =============================================================================
@dataclass
class Hit:
    chunk: Chunk
    score: float  # cosine similarity (meaning)
    keyword_score: float = 0.0  # BM25 (exact words), Step 4


class VectorIndex:
    """Stores chunks + their embeddings, and finds the closest ones to a question.

    A real vector database (pgvector, Qdrant, Pinecone) does the same job,
    but fast for millions of chunks. For a few dozen chunks, a loop is fine.
    """

    def __init__(self, embedder_name: str, chunks: list[Chunk], vectors: list[list[float]]):
        self.embedder_name = embedder_name
        self.chunks = chunks
        self.vectors = vectors
        self._bm25: BM25 | None = None

    @property
    def bm25(self) -> BM25:
        if self._bm25 is None:  # built on first use, it's fast
            self._bm25 = BM25([c.for_embedding() for c in self.chunks])
        return self._bm25

    def search(self, query_vector: list[float], top_k: int, min_score: float) -> list[Hit]:
        """Step 3: meaning only."""
        hits = [Hit(c, cosine_similarity(query_vector, v)) for c, v in zip(self.chunks, self.vectors)]
        hits = [h for h in hits if h.score >= min_score]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def hybrid_search(self, query: str, query_vector: list[float], top_k: int, min_score: float) -> list[Hit]:
        """Step 4: meaning + keywords, combined with Reciprocal Rank Fusion.

        A chunk may enter if its MEANING is close enough (cosine >= min_score)
        OR it is one of the top 3 KEYWORD matches. Then RRF decides the order.
        """
        cos = [cosine_similarity(query_vector, v) for v in self.vectors]
        kw = self.bm25.scores(query)
        by_meaning = sorted(range(len(cos)), key=lambda i: cos[i], reverse=True)
        by_keywords = [i for i in sorted(range(len(kw)), key=lambda i: kw[i], reverse=True) if kw[i] > 0]

        allowed = {i for i in by_meaning if cos[i] >= min_score} | set(by_keywords[:3])
        fused = reciprocal_rank_fusion([by_meaning, by_keywords])
        order = sorted(allowed, key=lambda i: fused[i], reverse=True)
        return [Hit(self.chunks[i], cos[i], kw[i]) for i in order[:top_k]]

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
        k, min_score = self.settings.rag_top_k, self.settings.rag_min_score
        if self.settings.rag_search_mode == "hybrid":
            return index.hybrid_search(question, query_vector, k, min_score)
        return index.search(query_vector, k, min_score)


# =============================================================================
# 5b. FOLLOW-UP QUESTIONS - Step 4
# =============================================================================
async def rewrite_query(model: ChatModel, messages: list[dict]) -> str:
    """Turn a follow-up like "And sick leave?" into a full question using the chat so far.

    Searching for "And sick leave?" alone works badly; "How many sick leave days do I get?" works well.
    First message? Nothing to rewrite. If the AI call fails, we just search the original text.
    """
    question = messages[-1]["content"]
    if len(messages) < 2:
        return question
    chat = "\n".join(f"{m['role'].title()}: {m['content'][:500]}" for m in messages[-7:-1])
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    }
    user = f"<conversation>\n{chat}\n</conversation>\n<last_message>\n{question}\n</last_message>"
    try:
        raw = await model.generate_json(REWRITE_PROMPT_FILE.read_text(encoding="utf-8"), user, schema)
        rewritten = json.loads(raw)["query"].strip()
    except (LLMError, ValueError, KeyError, TypeError):
        return question
    return rewritten or question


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
