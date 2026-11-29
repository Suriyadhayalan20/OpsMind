"""Step 9: track every AI call (tokens, time, cost, errors) + choose a cheap or strong model.

MeteredModel 📊 wraps any provider. After each call it saves one row in data/opsmind.db:
    time, provider, model, kind (chat/json/agent/voice), input tokens, output tokens, latency, ok?
Then /api/metrics and the /metrics page show totals, speed, and cost.

RoutedModel 🔀 sends easy work to a cheap fast model and hard work to a strong model:
    short simple chat question, classification, transcription  -> cheap
    long/complex chat question, agent (tools, actions)         -> strong
"""

import re
import sqlite3
import time
from collections.abc import AsyncIterator
from pathlib import Path

from app import store
from app.config import Settings
from app.llm import AgentReply, ChatModel, LLMError

# US$ per 1 million tokens (input, output). Update from each provider's pricing page.
# Gemini is 0 here because this project uses the free plan; put the paid prices if billing is turned on.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "gemini-flash-latest": (0.0, 0.0),
    "gemini-flash-lite-latest": (0.0, 0.0),
}

SCHEMA = """CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, provider TEXT, model TEXT, kind TEXT,
    input_tokens INTEGER, output_tokens INTEGER, latency_ms INTEGER, ok INTEGER, cost_usd REAL);
CREATE TABLE IF NOT EXISTS guard_events (id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, kind TEXT, detail TEXT);"""


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    p_in, p_out = PRICES.get(model, (0.0, 0.0))
    return (tokens_in * p_in + tokens_out * p_out) / 1_000_000


def _db(path: Path | None) -> sqlite3.Connection:
    con = store.connect(path)
    con.executescript(SCHEMA)
    return con


def record_call(provider: str, model: str, kind: str, tokens: tuple[int, int], latency_ms: int, ok: bool,
                db_path: Path | None = None) -> None:
    try:
        with _db(db_path) as con:
            con.execute(
                "INSERT INTO llm_calls (created, provider, model, kind, input_tokens, output_tokens, latency_ms, ok, cost_usd)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (store.now(), provider, model, kind, tokens[0], tokens[1], latency_ms, int(ok), cost_usd(model, *tokens)),
            )
    except sqlite3.Error:
        pass  # metrics must never break the real request


def record_guard(kind: str, detail: str, db_path: Path | None = None) -> None:
    try:
        with _db(db_path) as con:
            con.execute("INSERT INTO guard_events (created, kind, detail) VALUES (?,?,?)", (store.now(), kind, detail))
    except sqlite3.Error:
        pass


def summary(db_path: Path | None = None) -> dict:
    with _db(db_path) as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM llm_calls ORDER BY id")]
        guards = [dict(r) for r in con.execute("SELECT kind, COUNT(*) AS n FROM guard_events GROUP BY kind")]
    lat = sorted(r["latency_ms"] for r in rows)

    def p(q: float) -> int:
        return lat[min(len(lat) - 1, int(q * len(lat)))] if lat else 0

    by_model: dict[str, dict] = {}
    for r in rows:
        m = by_model.setdefault(f"{r['provider']}/{r['model']}", {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        m["calls"] += 1
        m["input_tokens"] += r["input_tokens"]
        m["output_tokens"] += r["output_tokens"]
        m["cost_usd"] = round(m["cost_usd"] + r["cost_usd"], 6)
    by_kind: dict[str, int] = {}
    for r in rows:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return {
        "calls": len(rows),
        "errors": sum(1 for r in rows if not r["ok"]),
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
        "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        "latency_ms": {"p50": p(0.5), "p95": p(0.95)},
        "by_model": by_model,
        "by_kind": by_kind,
        "guards": {g["kind"]: g["n"] for g in guards},
        "recent": rows[-15:][::-1],
    }


class MeteredModel:
    """Wraps a provider and records every call. Same methods as any ChatModel."""

    def __init__(self, inner: ChatModel, provider: str, db_path: Path | None = None):
        self.inner, self.provider, self.db_path = inner, provider, db_path

    @property
    def model_name(self) -> str:
        return getattr(self.inner, "model_name", "unknown")

    def _start(self) -> float:
        if hasattr(self.inner, "last_usage"):
            self.inner.last_usage = (0, 0)  # so a failed call never re-counts the previous call's tokens
        return time.perf_counter()

    def _save(self, kind: str, start: float, ok: bool) -> None:
        tokens = getattr(self.inner, "last_usage", (0, 0))
        record_call(self.provider, self.model_name, kind, tokens, int((time.perf_counter() - start) * 1000), ok, self.db_path)

    async def stream_answer(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        start, ok = self._start(), False
        try:
            async for piece in self.inner.stream_answer(system, messages):
                yield piece
            ok = True
        finally:
            self._save("chat", start, ok)

    async def generate_json(self, system: str, user: str, schema: dict, media: list[dict] | None = None) -> str:
        start, ok = self._start(), False
        try:
            out = await self.inner.generate_json(system, user, schema, media=media)
            ok = True
            return out
        finally:
            self._save("json", start, ok)

    async def agent_turn(self, system: str, messages: list[dict], tools: list[dict]) -> AgentReply:
        start, ok = self._start(), False
        try:
            out = await self.inner.agent_turn(system, messages, tools)
            ok = True
            return out
        finally:
            self._save("agent", start, ok)

    async def transcribe(self, audio_b64: str, mime_type: str) -> str:
        start, ok = self._start(), False
        try:
            out = await self.inner.transcribe(audio_b64, mime_type)
            ok = True
            return out
        finally:
            self._save("voice", start, ok)


HARD_WORDS = re.compile(r"\b(why|compare|explain|difference|calculate|eligible|complain|legal|fraud|steps|and also)\b", re.I)


def is_hard(question: str) -> bool:
    """Simple rule: long questions, or ones that need reasoning, go to the strong model."""
    return len(question.split()) > 25 or bool(HARD_WORDS.search(question))


class RoutedModel:
    """Cheap model for easy work, strong model for hard work.
    If the strong model fails (busy, limit), FALL BACK to the cheap one - a weaker answer beats an error."""

    def __init__(self, cheap: ChatModel, strong: ChatModel):
        self.cheap, self.strong = cheap, strong
        self.last_route = ""

    def _pick(self, hard: bool) -> ChatModel:
        self.last_route = "strong" if hard else "cheap"
        return self.strong if hard else self.cheap

    async def stream_answer(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        model = self._pick(is_hard(messages[-1]["content"]))
        started = False
        try:
            async for piece in model.stream_answer(system, messages):
                started = True
                yield piece
        except LLMError:
            if model is self.cheap or started:  # nothing to fall back to, or half an answer already sent
                raise
            self.last_route = "strong->cheap (fallback)"
            async for piece in self.cheap.stream_answer(system, messages):
                yield piece

    async def generate_json(self, system: str, user: str, schema: dict, media: list[dict] | None = None) -> str:
        return await self._pick(False).generate_json(system, user, schema, media=media)

    async def agent_turn(self, system: str, messages: list[dict], tools: list[dict]) -> AgentReply:
        try:
            return await self._pick(True).agent_turn(system, messages, tools)
        except LLMError:
            self.last_route = "strong->cheap (fallback)"
            return await self.cheap.agent_turn(system, messages, tools)

    async def transcribe(self, audio_b64: str, mime_type: str) -> str:
        return await self._pick(False).transcribe(audio_b64, mime_type)


def build_model(settings: Settings, create) -> ChatModel:
    """The model the app uses: metered, and routed if ROUTING_ENABLED=true."""
    provider = settings.llm_provider
    if not settings.routing_enabled:
        return MeteredModel(create(settings), provider)
    field = {"claude": "llm_model", "gemini": "gemini_model", "ollama": "ollama_model"}[provider]
    cheap = create(settings.model_copy(update={field: settings.cheap_model}))
    strong = create(settings.model_copy(update={field: settings.strong_model}))
    return RoutedModel(MeteredModel(cheap, provider), MeteredModel(strong, provider))
