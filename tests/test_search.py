"""Step 4 tests: keyword search (BM25), hybrid ranking (RRF), follow-up rewriting, retries."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import LLMError
from app.main import app, get_chat_model, get_retriever
from app.rag import (
    BM25,
    Chunk,
    GeminiEmbedder,
    Retriever,
    VectorIndex,
    reciprocal_rank_fusion,
    rewrite_query,
    tokenize,
)


def run(coro):
    return asyncio.run(coro)


# ---------- BM25 keyword search ----------

def test_tokenize_keeps_codes_and_drops_common_words():
    assert tokenize("What is the NEFT charge for comp-off?") == ["neft", "charge", "comp-off"]


def test_bm25_rare_word_wins():
    docs = ["account balance account fees", "NEFT transfer timing", "account opening"]
    scores = BM25(docs).scores("NEFT")
    assert scores.index(max(scores)) == 1
    assert scores[0] == 0  # no shared word -> 0


# ---------- Reciprocal Rank Fusion ----------

def test_rrf_rewards_chunks_high_in_both_lists():
    fused = reciprocal_rank_fusion([[0, 1, 2], [1, 2, 0]])
    assert max(fused, key=fused.get) == 1  # 2nd + 1st beats 1st + 3rd


# ---------- hybrid search ----------

CHUNKS = [
    Chunk("b/t.md", "Transfers", "NEFT and IMPS", "NEFT costs Rs 2.50 at the branch."),
    Chunk("b/c.md", "Cards", "Card limits", "ATM limit is Rs 50,000 per day."),
    Chunk("b/a.md", "Account", "Minimum balance", "Keep Rs 10,000 balance."),
]


def test_hybrid_finds_keyword_match_that_meaning_search_misses():
    # Pretend the embedding model thinks "Card limits" is closest and NEFT is far (vector [0, 0]).
    vectors = [[0.0, 1.0], [1.0, 0.0], [0.7, 0.7]]
    index = VectorIndex("fake", CHUNKS, vectors)
    query_vector = [1.0, 0.0]

    meaning_only = index.search(query_vector, top_k=3, min_score=0.5)
    assert "NEFT and IMPS" not in [h.chunk.section for h in meaning_only]  # below threshold

    hybrid = index.hybrid_search("NEFT charges?", query_vector, top_k=3, min_score=0.5)
    assert "NEFT and IMPS" in [h.chunk.section for h in hybrid]  # rescued by keywords
    neft = next(h for h in hybrid if h.chunk.section == "NEFT and IMPS")
    assert neft.keyword_score > 0


def test_retriever_uses_search_mode_setting(tmp_path):
    VectorIndex("fake", CHUNKS, [[0.0, 1.0], [1.0, 0.0], [0.7, 0.7]]).save(tmp_path / "bank.json")

    class FixedEmbedder:
        name = "fake"

        async def embed(self, texts, is_query):
            return [[1.0, 0.0] for _ in texts]

    def sections(mode):
        r = Retriever(Settings(index_dir=tmp_path, rag_min_score=0.5, rag_search_mode=mode), FixedEmbedder())
        return [h.chunk.section for h in run(r.search("bank", "NEFT charges?"))]

    assert "NEFT and IMPS" not in sections("vector")
    assert "NEFT and IMPS" in sections("hybrid")


# ---------- follow-up rewriting ----------

class FakeRewriter:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    async def generate_json(self, system, user, schema):
        self.calls.append(user)
        if self.error:
            raise self.error
        return self.answer


def test_first_message_is_not_rewritten():
    model = FakeRewriter(json.dumps({"query": "should not be used"}))
    assert run(rewrite_query(model, [{"role": "user", "content": "How many leaves?"}])) == "How many leaves?"
    assert model.calls == []  # no AI call wasted


def test_followup_is_rewritten_with_the_conversation():
    model = FakeRewriter(json.dumps({"query": "How many sick leave days do I get?"}))
    messages = [
        {"role": "user", "content": "How many casual leaves?"},
        {"role": "assistant", "content": "12 days."},
        {"role": "user", "content": "And sick leave?"},
    ]
    assert run(rewrite_query(model, messages)) == "How many sick leave days do I get?"
    assert "How many casual leaves?" in model.calls[0]
    assert "<last_message>\nAnd sick leave?" in model.calls[0]


@pytest.mark.parametrize("model", [FakeRewriter(error=LLMError("busy")), FakeRewriter("not json")])
def test_rewrite_falls_back_to_original_on_problems(model):
    messages = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "And sick leave?"}]
    assert run(rewrite_query(model, messages)) == "And sick leave?"


def test_chat_route_searches_with_rewritten_query(monkeypatch):
    from app import main

    class Model(FakeRewriter):
        async def stream_answer(self, system, messages):
            yield "ok"

    class SpyRetriever:
        query = None

        async def search(self, industry_id, question):
            SpyRetriever.query = question
            return []

    monkeypatch.setattr(main.settings, "rag_rewrite_followups", True)
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_chat_model] = lambda: Model(json.dumps({"query": "How many sick leave days?"}))
    app.dependency_overrides[get_retriever] = lambda: SpyRetriever()
    try:
        res = TestClient(app).post("/api/chat", json={"industry_id": "hr", "messages": [
            {"role": "user", "content": "Casual leaves?"}, {"role": "assistant", "content": "12."},
            {"role": "user", "content": "And sick?"}]})
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)
    assert SpyRetriever.query == "How many sick leave days?"
    assert json.loads(res.headers["x-search-query"]) == "How many sick leave days?"


# ---------- embedding retry ----------

def test_gemini_embedder_retries_when_rate_limited():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={})
        return httpx.Response(200, json={"embeddings": [{"values": [0.5]}]})

    embedder = GeminiEmbedder(Settings(gemini_api_key="k"), transport=httpx.MockTransport(handler))
    embedder.retry_wait_scale = 0
    assert run(embedder.embed(["hi"], is_query=True)) == [[0.5]]
    assert calls["n"] == 2
