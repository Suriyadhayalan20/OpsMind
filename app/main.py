"""OpsMind API - the main entry point.

Run:  uvicorn app.main:app --reload
Open: http://localhost:8000
"""

import json
import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Literal

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app.agent import AgentResult, decide, run_agent
from app.classifier import ClassificationError, ClassifyResponse, classify_ticket
from app.tools import ToolContext
from app.config import BASE_DIR, settings
from app.industries import Industry, load_industries
from app.llm import ChatModel, LLMError, create_chat_model
from app.multimodal import MediaInput, PhotoAnalysis, analyze_photo, check_media
from app.rag import Retriever, build_rag_prompt, create_embedder, rewrite_query
from app.safety import guard
from app.usage import build_model, record_guard, summary

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("opsmind")

app = FastAPI(title="OpsMind", version="0.9.0", description="Multi-industry AI assistant")


# ---------- Step 9: rate limit (protects the free AI quota) ----------
_hits: dict[str, deque] = defaultdict(deque)


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    limit = settings.rate_limit_per_minute
    if limit and request.method == "POST" and request.url.path.startswith("/api/"):
        ip = request.client.host if request.client else "unknown"
        now, window = time.monotonic(), _hits[ip]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            return JSONResponse({"detail": "Too many requests. Please wait a minute."}, status_code=429)
        window.append(now)
    return await call_next(request)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


# ---------- Dependencies (easy to swap in tests) ----------

@lru_cache
def get_industries() -> dict[str, Industry]:
    return load_industries(settings.industries_dir)


@lru_cache
def get_chat_model() -> ChatModel:
    log.info("Using LLM provider: %s (routing=%s)", settings.llm_provider, settings.routing_enabled)
    return build_model(settings, create_chat_model)  # Step 9: metered (+ routed if turned on)


def _guard_messages(messages: list[dict]) -> list[dict]:
    """Step 9: hide private data in user messages and flag injection tricks, before the AI sees them."""
    out = []
    for m in messages:
        if m["role"] == "user":
            g = guard(m["content"])
            if g.injection:
                record_guard("injection_flag", g.text[:200])
                if settings.block_prompt_injection:
                    raise HTTPException(status_code=400, detail="This message looks like an attempt to override the assistant's rules.")
            if settings.mask_pii and g.masked:
                record_guard("pii_masked", ",".join(g.masked))
                m = {**m, "content": g.text}
        out.append(m)
    return out


@lru_cache
def get_retriever() -> Retriever | None:
    """Step 3: RAG. Returns None if no index was built yet (chat still works, without documents)."""
    if not settings.index_dir.exists():
        log.warning("No RAG index found. Run:  python -m scripts.build_index")
        return None
    return Retriever(settings, create_embedder(settings))


# ---------- Request models (input checking) ----------

class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)

    @field_validator("content")
    @classmethod
    def not_too_long(cls, v: str) -> str:
        if len(v) > settings.max_message_chars:
            raise ValueError(f"Message is longer than {settings.max_message_chars} characters")
        return v


class ChatRequest(BaseModel):
    industry_id: str
    messages: list[Message] = Field(min_length=1, max_length=50)

    @field_validator("messages")
    @classmethod
    def last_is_user(cls, v: list[Message]) -> list[Message]:
        if v[-1].role != "user":
            raise ValueError("The last message must be from the user")
        return v


# ---------- Routes ----------

@app.get("/")
def home() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/agent")
def agent_page() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "agent.html")


@app.get("/classify")
def classify_page() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "classify.html")

@app.get("/hello")
def hello() -> dict:
    return {"message": "Hello from Suriya!"}

@app.get("/health")
def health() -> dict:
    return {"status": "ok", "provider": settings.llm_provider, "routing": settings.routing_enabled,
            "rag_index": settings.index_dir.exists()}


@app.get("/metrics")
def metrics_page() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "metrics.html")


@app.get("/api/metrics")
def metrics() -> dict:
    """Step 9: how many AI calls, tokens, cost, speed, errors, and safety events."""
    return summary()


@app.get("/api/industries")
def list_industries(industries: dict[str, Industry] = Depends(get_industries)) -> list[dict]:
    return [
        {
            "id": i.id,
            "name": i.name,
            "icon": i.icon,
            "description": i.description,
            "sample_questions": i.sample_questions,
        }
        for i in industries.values()
    ]


@app.post("/api/chat")
async def chat(
    req: ChatRequest,
    industries: dict[str, Industry] = Depends(get_industries),
    model: ChatModel = Depends(get_chat_model),
    retriever: Retriever | None = Depends(get_retriever),
) -> StreamingResponse:
    industry = industries.get(req.industry_id)
    if industry is None:
        raise HTTPException(status_code=404, detail=f"Unknown industry '{req.industry_id}'")

    messages = _guard_messages([m.model_dump() for m in req.messages])

    # ---- Step 3: RAG - find the matching company document pieces first ----
    system = industry.system_prompt
    sources: list[dict] = []
    search_query = messages[-1]["content"]
    if retriever is not None:
        try:
            # Step 4: follow-up like "and sick leave?" -> full question (if turned on in .env)
            if settings.rag_rewrite_followups:
                search_query = await rewrite_query(model, messages)
            hits = await retriever.search(industry.id, search_query)
            system = build_rag_prompt(industry.system_prompt, hits)
            sources = [{"source": h.chunk.source, "section": h.chunk.section, "score": round(h.score, 2)} for h in hits]
        except LLMError as e:
            # Search failed (e.g. no internet): answer without documents instead of failing.
            log.warning("RAG search failed, answering without documents: %s", e.user_message)

    log.info(
        "chat industry=%s turns=%d query=%r sources=%s",
        industry.id, len(messages), search_query[:80], [s["source"] for s in sources],
    )

    async def generate() -> AsyncIterator[str]:
        try:
            async for piece in model.stream_answer(system, messages):
                yield piece
        # Most specific errors first, so each gets a clear message.
        except LLMError as e:
            log.error("LLM error: %s", e.user_message)
            yield f"\n[Error: {e.user_message}]"
        except anthropic.AuthenticationError:
            log.error("LLM auth failed - check ANTHROPIC_API_KEY")
            yield "\n[Error: AI service login failed. Check the API key in .env]"
        except anthropic.RateLimitError:
            log.warning("LLM rate limited")
            yield "\n[Error: Too many requests. Please wait a moment and try again.]"
        except anthropic.APIStatusError as e:
            log.error("LLM API error status=%s", e.status_code)
            yield f"\n[Error: AI service returned an error ({e.status_code}).]"
        except anthropic.APIConnectionError:
            log.error("LLM connection failed")
            yield "\n[Error: Could not reach the AI service. Check your internet.]"
        except TypeError as e:
            # The SDK raises this when no API key / login is found at all.
            log.error("LLM client setup failed: %s", e)
            yield "\n[Error: No API key found. Add ANTHROPIC_API_KEY to .env]"
        except Exception:
            # Last safety net: log the full error for us, show a simple message to the user.
            log.exception("Unexpected error while answering")
            yield "\n[Error: Something went wrong. Please try again.]"

    # The answer is streamed as plain text, so the sources travel in a header.
    # (Headers must be plain ASCII - json.dumps escapes anything else.)
    headers = {"X-Sources": json.dumps(sources), "X-Search-Query": json.dumps(search_query)}
    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8", headers=headers)


# ---------- Step 6: agent with tools ----------

class AgentRequest(BaseModel):
    industry_id: str
    messages: list[Message] = Field(min_length=1, max_length=50)
    image: MediaInput | None = None  # Step 7: optional photo with the last message

    @field_validator("messages")
    @classmethod
    def last_is_user(cls, v: list[Message]) -> list[Message]:
        if v[-1].role != "user":
            raise ValueError("The last message must be from the user")
        return v


class DecideRequest(BaseModel):
    pending_id: str
    approve: bool


def _agent_response(result: AgentResult) -> dict:
    return {
        "reply": result.reply,
        "steps": [{"tool": s.tool, "args": s.args, "result": s.result, "status": s.status} for s in result.steps],
        "pending": (
            {"id": result.pending.id, "tool": result.pending.queue[0].name, "args": result.pending.queue[0].args}
            if result.pending else None
        ),
    }


def _agent_error(e: Exception) -> HTTPException:
    if isinstance(e, LLMError):
        return HTTPException(status_code=502, detail=e.user_message)
    if isinstance(e, anthropic.APIError):
        return HTTPException(status_code=502, detail="AI service returned an error. Please try again.")
    return HTTPException(status_code=502, detail="No API key found. Add it to .env")


@app.post("/api/agent")
async def agent(
    req: AgentRequest,
    industries: dict[str, Industry] = Depends(get_industries),
    model: ChatModel = Depends(get_chat_model),
    retriever: Retriever | None = Depends(get_retriever),
) -> dict:
    industry = industries.get(req.industry_id)
    if industry is None:
        raise HTTPException(status_code=404, detail=f"Unknown industry '{req.industry_id}'")
    ctx = ToolContext(industry.id, retriever)
    history = _guard_messages([m.model_dump() for m in req.messages])
    photo = None
    try:
        if req.image:  # Step 7: describe the photo, add it as text so the agent (and its tools) can use it
            photo = await analyze_photo(model, industry, _media(req.image, "image"), history[-1]["content"])
            history[-1]["content"] += "\n\n[" + photo.as_text() + "]"
        result = await run_agent(model, industry, history, ctx, settings.llm_provider)
    except (LLMError, anthropic.APIError, TypeError) as e:
        raise _agent_error(e) from None
    log.info("agent industry=%s tools=%s pending=%s photo=%s", industry.id, [s.tool for s in result.steps], bool(result.pending), bool(photo))
    return {**_agent_response(result), "photo": photo.model_dump() if photo else None}


@app.post("/api/agent/decide")
async def agent_decide(
    req: DecideRequest,
    industries: dict[str, Industry] = Depends(get_industries),
    model: ChatModel = Depends(get_chat_model),
    retriever: Retriever | None = Depends(get_retriever),
) -> dict:
    try:
        result = await decide(
            model, industries, req.pending_id, req.approve, lambda ind: ToolContext(ind, retriever), settings.llm_provider
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'\"")) from None
    except (LLMError, anthropic.APIError, TypeError) as e:
        raise _agent_error(e) from None
    log.info("agent decision approve=%s tools=%s", req.approve, [s.tool for s in result.steps])
    return _agent_response(result)


# ---------- Step 7: photos and voice ----------

def _media(media: MediaInput, kind: str) -> dict:
    try:
        return check_media(media, kind)  # type and size check
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


class PhotoRequest(BaseModel):
    industry_id: str
    image: MediaInput
    text: str = Field(default="", max_length=2000)


class TranscribeRequest(BaseModel):
    audio: MediaInput


@app.post("/api/photo", response_model=PhotoAnalysis)
async def photo(
    req: PhotoRequest,
    industries: dict[str, Industry] = Depends(get_industries),
    model: ChatModel = Depends(get_chat_model),
) -> PhotoAnalysis:
    industry = industries.get(req.industry_id)
    if industry is None:
        raise HTTPException(status_code=404, detail=f"Unknown industry '{req.industry_id}'")
    image = _media(req.image, "image")
    try:
        return await analyze_photo(model, industry, image, req.text)
    except (LLMError, anthropic.APIError, TypeError) as e:
        raise _agent_error(e) from None


@app.post("/api/transcribe")
async def transcribe(req: TranscribeRequest, model: ChatModel = Depends(get_chat_model)) -> dict:
    audio = _media(req.audio, "audio")
    try:
        text = await model.transcribe(audio["data"], audio["mime_type"])
    except (LLMError, anthropic.APIError, TypeError) as e:
        raise _agent_error(e) from None
    log.info("transcribe chars=%d", len(text))
    return {"text": text}


# ---------- Step 2: ticket classifier ----------

class ClassifyRequest(BaseModel):
    industry_id: str
    text: str = Field(min_length=3, max_length=5000)
    image: MediaInput | None = None  # Step 7: optional photo (damage, bill...)


@app.post("/api/classify", response_model=ClassifyResponse)
async def classify(
    req: ClassifyRequest,
    industries: dict[str, Industry] = Depends(get_industries),
    model: ChatModel = Depends(get_chat_model),
) -> ClassifyResponse:
    industry = industries.get(req.industry_id)
    if industry is None:
        raise HTTPException(status_code=404, detail=f"Unknown industry '{req.industry_id}'")
    if not industry.ticket_categories:
        raise HTTPException(status_code=400, detail=f"Industry '{industry.id}' has no ticket_categories")

    try:
        text, photo = _guard_messages([{"role": "user", "content": req.text}])[0]["content"], None
        if req.image:  # Step 7: look at the photo first, then classify text + what was seen
            photo = await analyze_photo(model, industry, _media(req.image, "image"), text)
            text = text + "\n\n[" + photo.as_text() + "]"
        response = await classify_ticket(model, industry, text, provider=settings.llm_provider)
        response.photo = photo.model_dump() if photo else None
    # 502 = "the service behind me (the AI) failed", not our app.
    except LLMError as e:
        raise HTTPException(status_code=502, detail=e.user_message) from None
    except ClassificationError as e:
        log.warning("classify failed: %s", e)
        raise HTTPException(status_code=502, detail="The AI gave an invalid answer. Please try again.") from None
    except anthropic.AuthenticationError:
        raise HTTPException(status_code=502, detail="AI service login failed. Check the API key in .env") from None
    except anthropic.APIError:
        raise HTTPException(status_code=502, detail="AI service returned an error. Please try again.") from None
    except TypeError:
        raise HTTPException(status_code=502, detail="No API key found. Add it to .env") from None

    r = response.result
    log.info(
        "classify industry=%s category=%s priority=%s attempts=%d latency_ms=%d",
        industry.id, r.category, r.priority, response.attempts, response.latency_ms,
    )
    return response
