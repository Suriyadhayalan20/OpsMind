"""Step 3 tests: RAG. A fake embedder (word counting), so no internet and no cost."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import LLMError
from app.main import app, get_chat_model, get_retriever
from app.rag import (
    Chunk,
    GeminiEmbedder,
    Hit,
    OllamaEmbedder,
    Retriever,
    VectorIndex,
    build_index,
    build_rag_prompt,
    chunk_markdown,
    cosine_similarity,
)

DOC = """# Leave Policy

## Leave types per year
- Casual leave: 12 days
- Sick leave: 10 days

## Notice period
- After confirmation: 60 days
"""

VOCAB = ["leave", "casual", "sick", "notice", "period", "refund", "salary"]


class FakeEmbedder:
    """Counts words from VOCAB. Same words -> similar numbers. Good enough to test the logic."""

    name = "fake"

    async def embed(self, texts: list[str], is_query: bool) -> list[list[float]]:
        return [[float(t.lower().count(w)) for w in VOCAB] for t in texts]


def run(coro):
    return asyncio.run(coro)


# ---------- chunking ----------

def test_chunk_by_section_keeps_title_and_source():
    chunks = chunk_markdown(DOC, "hr/leave_policy.md")
    assert [c.section for c in chunks] == ["Leave types per year", "Notice period"]
    assert chunks[0].title == "Leave Policy"
    assert chunks[0].source == "hr/leave_policy.md"
    assert "12 days" in chunks[0].text
    assert chunks[0].for_embedding().startswith("Leave Policy > Leave types per year")


def test_long_section_is_cut_into_pieces():
    long_doc = "# T\n\n## Big\n" + "\n\n".join(["word " * 50] * 10)
    chunks = chunk_markdown(long_doc, "x.md", max_chars=600)
    assert len(chunks) > 1
    assert all(len(c.text) <= 600 for c in chunks)


# ---------- similarity ----------

def test_cosine_similarity():
    assert cosine_similarity([1, 0], [1, 0]) == pytest.approx(1.0)  # same meaning
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)  # unrelated
    assert cosine_similarity([0, 0], [1, 1]) == 0.0  # empty text, no crash


# ---------- index + retriever ----------

def make_settings(tmp_path: Path, **kw) -> Settings:
    (tmp_path / "data" / "hr").mkdir(parents=True)
    (tmp_path / "data" / "hr" / "leave_policy.md").write_text(DOC, encoding="utf-8")
    return Settings(data_dir=tmp_path / "data", index_dir=tmp_path / "index", rag_min_score=0.1, **kw)


def test_build_save_load_and_search(tmp_path):
    settings = make_settings(tmp_path)
    index = run(build_index("hr", settings, FakeEmbedder()))
    index.save(settings.index_dir / "hr.json")

    retriever = Retriever(settings, FakeEmbedder())
    hits = run(retriever.search("hr", "how many casual leave days?"))
    assert hits[0].chunk.section == "Leave types per year"  # best match first
    assert hits[0].score > (hits[1].score if len(hits) > 1 else 0)


def test_min_score_filters_unrelated(tmp_path):
    settings = make_settings(tmp_path)
    run(build_index("hr", settings, FakeEmbedder())).save(settings.index_dir / "hr.json")
    retriever = Retriever(settings, FakeEmbedder())
    assert run(retriever.search("hr", "when is my refund coming?")) == []


def test_no_index_means_no_hits(tmp_path):
    retriever = Retriever(Settings(index_dir=tmp_path), FakeEmbedder())
    assert run(retriever.search("hr", "anything")) == []


def test_index_from_other_embedder_is_rejected(tmp_path):
    settings = Settings(index_dir=tmp_path)
    VectorIndex("other-model", [], []).save(tmp_path / "hr.json")
    with pytest.raises(LLMError, match="build_index"):
        run(Retriever(settings, FakeEmbedder()).search("hr", "leave"))


# ---------- prompt ----------

def test_rag_prompt_has_documents_sources_and_rules():
    chunk = Chunk("hr/leave_policy.md", "Leave Policy", "Leave types per year", "Casual leave: 12 days")
    prompt = build_rag_prompt("You are an HR helper.", [Hit(chunk, 0.8)])
    assert prompt.startswith("You are an HR helper.")
    assert '<document source="hr/leave_policy.md" section="Leave types per year">' in prompt
    assert "Casual leave: 12 days" in prompt
    assert "Never guess a number" in prompt
    assert "{{" not in prompt


def test_rag_prompt_without_hits_says_so():
    assert "No matching company documents" in build_rag_prompt("x", [])


# ---------- chat route uses RAG ----------

class RecordingModel:
    def __init__(self):
        self.system = ""

    async def stream_answer(self, system, messages):
        self.system = system
        yield "You get 12 days."


def test_chat_route_sends_documents_to_ai_and_sources_to_browser(tmp_path):
    settings = make_settings(tmp_path)
    run(build_index("hr", settings, FakeEmbedder())).save(settings.index_dir / "hr.json")
    model = RecordingModel()
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_chat_model] = lambda: model
    app.dependency_overrides[get_retriever] = lambda: Retriever(settings, FakeEmbedder())
    try:
        res = TestClient(app).post(
            "/api/chat",
            json={"industry_id": "hr", "messages": [{"role": "user", "content": "casual leave per year?"}]},
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)

    assert res.status_code == 200
    assert "Casual leave: 12 days" in model.system  # the AI saw the document
    sources = json.loads(res.headers["x-sources"])
    assert sources[0]["source"] == "hr/leave_policy.md"


# ---------- embedders send the right request ----------

def capture(reply: dict):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=reply)

    return seen, httpx.MockTransport(handler)


def test_gemini_embedder_uses_query_task_type():
    seen, transport = capture({"embeddings": [{"values": [0.1, 0.2]}]})
    embedder = GeminiEmbedder(Settings(gemini_api_key="k", gemini_embedding_model="m"), transport=transport)
    assert run(embedder.embed(["hi"], is_query=True)) == [[0.1, 0.2]]
    assert seen["path"] == "/v1beta/models/m:batchEmbedContents"
    assert seen["body"]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"


def test_ollama_embedder_adds_prefix():
    seen, transport = capture({"embeddings": [[0.3]]})
    embedder = OllamaEmbedder(Settings(), transport=transport)
    assert run(embedder.embed(["hi"], is_query=False)) == [[0.3]]
    assert seen["body"]["input"] == ["search_document: hi"]
