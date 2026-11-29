"""Talking to the LLM.

All LLM calls go through this one file. Three providers are supported:
- "claude": Claude API by Anthropic (paid, strongest answers)
- "gemini": Gemini API by Google (free plan, cloud, can read photos and voice later)
- "ollama": free open-source models running on your own computer

Switch with one line in .env:  LLM_PROVIDER=claude  /  gemini  /  ollama

Later steps add more here:
- Step 3: send retrieved document chunks with the question (RAG)
- Step 6: tools (agent)
- Step 7: images and voice
- Step 9: use a cheap model for easy questions, a strong model for hard ones
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import httpx

from app.config import Settings


# ---------------------------------------------------------------- Step 6: tool calling types
@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class AgentReply:
    """One AI turn in the agent loop: some text and/or tool calls it wants us to run."""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None  # the provider's own message, replayed as-is next turn (keeps hidden thinking data intact)


# Our own neutral message format inside the agent loop:
#   {"role": "user", "content": "..."}
#   {"role": "assistant", "content": "...", "tool_calls": [{"id", "name", "args"}], "raw": ..., "provider": "gemini"}
#   {"role": "tool", "tool_call_id": "...", "name": "...", "content": {...}}
# Each provider class converts this to its own API format.


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]


class LLMError(Exception):
    """An LLM problem with a simple message we can show to the user."""

    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class ChatModel(Protocol):
    """What every AI provider must be able to do. Claude, Gemini, Ollama, and the fake models in tests all follow this."""

    def stream_answer(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        """Chat: yield the answer piece by piece."""
        ...

    async def generate_json(self, system: str, user: str, schema: dict, media: list[dict] | None = None) -> str:
        """Step 2: return ONE answer as JSON text that follows `schema` (structured output).
        Step 7: `media` = optional photos/audio: [{"mime_type": "image/jpeg", "data": "<base64>"}]."""
        ...

    async def transcribe(self, audio_b64: str, mime_type: str) -> str:
        """Step 7: speech to text."""
        ...

    async def agent_turn(self, system: str, messages: list[dict], tools: list[dict]) -> AgentReply:
        """Step 6: one turn of the agent loop. `tools` = [{"name", "description", "parameters"}]."""
        ...


# ---------------------------------------------------------------- Claude (paid)

class ClaudeChatModel:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client: anthropic.AsyncAnthropic | None = None
        self.model_name = settings.llm_model
        self.last_usage = (0, 0)  # Step 9: (input tokens, output tokens) of the last call

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        # Create the client only when first needed, so the app can start without a key.
        if self._client is None:
            key = self.settings.anthropic_api_key
            self._client = anthropic.AsyncAnthropic(api_key=key) if key else anthropic.AsyncAnthropic()
        return self._client

    async def stream_answer(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        """Send the conversation to Claude and yield the answer piece by piece (streaming)."""
        async with self.client.beta.messages.stream(
            model=self.settings.llm_model,
            max_tokens=self.settings.llm_max_tokens,
            system=system,
            messages=messages,
            output_config={"effort": self.settings.llm_effort},
            # If the model declines a request, the API retries it on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            async for text in stream.text_stream:
                yield text
            final = await stream.get_final_message()
        self.last_usage = (final.usage.input_tokens, final.usage.output_tokens)

        if final.stop_reason == "refusal":
            yield "\n\nSorry, I can't help with that request."
        elif final.stop_reason == "max_tokens":
            yield "\n\n[Answer was cut off because it was too long.]"

    async def generate_json(self, system: str, user: str, schema: dict, media: list[dict] | None = None) -> str:
        """Structured output: Claude is forced to reply with JSON that matches `schema`. Can also see photos."""
        content: Any = user
        if media:
            if any(not m["mime_type"].startswith("image/") for m in media):
                raise LLMError("Claude can read photos but not audio here. Use Gemini for voice.")
            content = [
                *({"type": "image", "source": {"type": "base64", "media_type": m["mime_type"], "data": m["data"]}} for m in media),
                {"type": "text", "text": user},
            ]
        response = await self.client.beta.messages.create(
            model=self.settings.llm_model,
            max_tokens=self.settings.llm_max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={
                "effort": self.settings.llm_effort,
                "format": {"type": "json_schema", "schema": schema},
            },
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        self.last_usage = (response.usage.input_tokens, response.usage.output_tokens)
        if response.stop_reason == "refusal":
            raise LLMError("The AI declined to classify this text.")
        return next((b.text for b in response.content if b.type == "text"), "")

    async def transcribe(self, audio_b64: str, mime_type: str) -> str:
        raise LLMError("Voice needs Gemini. Set LLM_PROVIDER=gemini (free key) to use the microphone.")

    async def agent_turn(self, system: str, messages: list[dict], tools: list[dict]) -> AgentReply:
        """Claude tool use: the reply has "tool_use" blocks; we answer with "tool_result" blocks."""
        api_messages: list[dict] = []
        results: list[dict] = []
        for m in messages:
            if m["role"] == "tool":
                results.append({"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": json.dumps(m["content"])})
                continue
            if results:  # all tool results for one turn go back in ONE user message
                api_messages.append({"role": "user", "content": results})
                results = []
            if m["role"] == "user":
                api_messages.append({"role": "user", "content": m["content"]})
            elif m.get("provider") == "claude" and m.get("raw"):
                api_messages.append({"role": "assistant", "content": m["raw"]})  # replay unchanged (thinking blocks!)
            else:
                blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]} for c in m.get("tool_calls", [])]
                api_messages.append({"role": "assistant", "content": blocks})
        if results:
            api_messages.append({"role": "user", "content": results})

        response = await self.client.beta.messages.create(
            model=self.settings.llm_model,
            max_tokens=self.settings.llm_max_tokens,
            system=system,
            messages=api_messages,
            tools=[{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools],
            output_config={"effort": self.settings.llm_effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason == "refusal":
            raise LLMError("The AI declined this request.")
        self.last_usage = (response.usage.input_tokens, response.usage.output_tokens)
        raw = [b.model_dump(exclude_none=True) for b in response.content if b.type != "fallback"]
        text = "".join(b.text for b in response.content if b.type == "text")
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in response.content if b.type == "tool_use"]
        return AgentReply(text, calls, raw)


# ---------------------------------------------------------------- Gemini (Google, free plan)

class GeminiChatModel:
    """Google's Gemini models in the cloud. Get a free key at https://aistudio.google.com/apikey

    We ask for the stream in "SSE" format: the answer comes as many lines like
      data: {"candidates": [{"content": {"parts": [{"text": "Hel"}]}}]}
      data: {"candidates": [{"content": {"parts": [{"text": "lo"}]}, "finishReason": "STOP"}]}

    Two differences from Claude/Ollama:
    - Gemini calls the AI's role "model" (not "assistant").
    - The system prompt goes in a separate "systemInstruction" field.
    """

    base_url = "https://generativelanguage.googleapis.com"
    retry_wait_scale = 1.0  # tests set this to 0 so they don't actually wait

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport  # tests pass a fake transport here
        self.model_name = settings.gemini_model
        self.last_usage = (0, 0)

    async def stream_answer(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        key = self.settings.gemini_api_key
        if not key:
            raise LLMError("No Gemini API key found. Add GEMINI_API_KEY to .env")

        model = self.settings.gemini_model
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages
            ],
            "generationConfig": {"maxOutputTokens": self.settings.llm_max_tokens},
        }
        # The key goes in a header, never in the URL (URLs end up in logs).
        headers = {"x-goog-api-key": key}
        timeout = httpx.Timeout(120.0, connect=10.0)

        finish_reason = None
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=timeout, transport=self.transport) as client:
                async with client.stream(
                    "POST",
                    f"/v1beta/models/{model}:streamGenerateContent",
                    params={"alt": "sse"},
                    json=body,
                    headers=headers,
                ) as response:
                    if response.status_code != 200:
                        await response.aread()
                        raise LLMError(self._error_message(response, model))

                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        chunk = json.loads(line[len("data:"):])
                        self._read_usage(chunk)
                        candidates = chunk.get("candidates") or []
                        if not candidates:
                            # No answer at all: Gemini blocked the question itself.
                            if chunk.get("promptFeedback", {}).get("blockReason"):
                                finish_reason = "SAFETY"
                            continue
                        for part in candidates[0].get("content", {}).get("parts", []):
                            if part.get("text") and not part.get("thought"):
                                yield part["text"]
                        finish_reason = candidates[0].get("finishReason") or finish_reason

        except httpx.ConnectError:
            raise LLMError("Could not reach Gemini. Check your internet.") from None
        except httpx.TimeoutException:
            raise LLMError("Gemini took too long to answer. Please try again.") from None

        if finish_reason == "MAX_TOKENS":
            yield "\n\n[Answer was cut off because it was too long.]"
        elif finish_reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
            yield "\n\nSorry, I can't help with that request."

    async def generate_json(self, system: str, user: str, schema: dict, media: list[dict] | None = None) -> str:
        """Structured output: Gemini replies with JSON that matches `schema` (no streaming). Can see photos and hear audio."""
        key = self.settings.gemini_api_key
        if not key:
            raise LLMError("No Gemini API key found. Add GEMINI_API_KEY to .env")

        model = self.settings.gemini_model
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [
                *({"inlineData": {"mimeType": m["mime_type"], "data": m["data"]}} for m in media or []),
                {"text": user},
            ]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "temperature": 0,  # same input -> (almost) same output
            },
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, timeout=httpx.Timeout(120.0, connect=10.0), transport=self.transport
            ) as client:
                # "Busy" (503) and "too many requests" (429) are usually short problems.
                # Wait a bit and try again: 2s, then 5s. This is called "retry with backoff".
                for wait in [2, 5, None]:
                    response = await client.post(
                        f"/v1beta/models/{model}:generateContent",
                        json=body,
                        headers={"x-goog-api-key": key},
                    )
                    if response.status_code not in (429, 503) or wait is None:
                        break
                    await asyncio.sleep(wait * self.retry_wait_scale)
        except httpx.ConnectError:
            raise LLMError("Could not reach Gemini. Check your internet.") from None
        except httpx.TimeoutException:
            raise LLMError("Gemini took too long to answer. Please try again.") from None

        if response.status_code != 200:
            raise LLMError(self._error_message(response, model))
        self._read_usage(response.json())
        candidates = response.json().get("candidates") or []
        if not candidates:
            raise LLMError("Gemini declined to classify this text.")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))

    async def transcribe(self, audio_b64: str, mime_type: str) -> str:
        """Step 7: speech to text. Gemini listens to the audio and writes what was said."""
        schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}
        raw = await self.generate_json(
            "You transcribe speech. Write exactly what the speaker says, in the language they speak. "
            "Do not answer or add anything. If there is no clear speech, return an empty text.",
            "Transcribe this audio.",
            schema,
            media=[{"mime_type": mime_type, "data": audio_b64}],
        )
        try:
            return json.loads(raw)["text"].strip()
        except (ValueError, KeyError, TypeError):
            raise LLMError("Could not understand the audio. Please try again.") from None

    async def agent_turn(self, system: str, messages: list[dict], tools: list[dict]) -> AgentReply:
        """Gemini function calling: the reply has "functionCall" parts; we answer with "functionResponse" parts."""
        key = self.settings.gemini_api_key
        if not key:
            raise LLMError("No Gemini API key found. Add GEMINI_API_KEY to .env")
        contents: list[dict] = []
        results: list[dict] = []
        for m in messages:
            if m["role"] == "tool":
                resp = {"name": m["name"], "response": {"result": m["content"]}}
                if not m["tool_call_id"].startswith("call_"):  # Gemini gave this call an id -> send it back
                    resp["id"] = m["tool_call_id"]
                results.append({"functionResponse": resp})
                continue
            if results:
                contents.append({"role": "user", "parts": results})
                results = []
            if m["role"] == "user":
                contents.append({"role": "user", "parts": [{"text": m["content"]}]})
            elif m.get("provider") == "gemini" and m.get("raw"):
                contents.append({"role": "model", "parts": m["raw"]})  # replay unchanged (keeps thought signatures)
            else:
                parts = [{"text": m["content"]}] if m.get("content") else []
                parts += [{"functionCall": {"name": c["name"], "args": c["args"]}} for c in m.get("tool_calls", [])]
                contents.append({"role": "model", "parts": parts})
        if results:
            contents.append({"role": "user", "parts": results})

        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "tools": [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"], "parametersJsonSchema": t["parameters"]} for t in tools
            ]}],
            "generationConfig": {"temperature": 0},
        }
        model = self.settings.gemini_model
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, timeout=httpx.Timeout(120.0, connect=10.0), transport=self.transport
            ) as client:
                for wait in [2, 5, None]:
                    response = await client.post(
                        f"/v1beta/models/{model}:generateContent", json=body, headers={"x-goog-api-key": key}
                    )
                    if response.status_code not in (429, 503) or wait is None:
                        break
                    await asyncio.sleep(wait * self.retry_wait_scale)
        except httpx.ConnectError:
            raise LLMError("Could not reach Gemini. Check your internet.") from None
        except httpx.TimeoutException:
            raise LLMError("Gemini took too long to answer. Please try again.") from None
        if response.status_code != 200:
            raise LLMError(self._error_message(response, model))

        self._read_usage(response.json())
        candidates = response.json().get("candidates") or []
        if not candidates:
            raise LLMError("Gemini declined this request.")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        calls = [
            ToolCall(p["functionCall"].get("id") or new_call_id(), p["functionCall"]["name"], p["functionCall"].get("args", {}))
            for p in parts if "functionCall" in p
        ]
        return AgentReply(text, calls, parts)

    def _read_usage(self, data: dict) -> None:
        meta = data.get("usageMetadata")
        if meta:
            self.last_usage = (meta.get("promptTokenCount", 0), meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0))

    @staticmethod
    def _error_message(response: httpx.Response, model: str) -> str:
        """Turn Gemini's error into a simple message for the user."""
        status = response.status_code
        try:
            detail = response.json().get("error", {}).get("message", "")
        except ValueError:
            detail = ""
        if status == 429:
            return "Gemini free limit reached. Wait a minute and try again."
        if status in (401, 403) or "API key" in detail:
            return "Gemini login failed. Check GEMINI_API_KEY in .env"
        if status == 404:
            return f"Gemini model '{model}' not found. Check GEMINI_MODEL in .env"
        if status == 503:
            return "Gemini is busy right now. Try again soon, or use GEMINI_MODEL=gemini-flash-lite-latest"
        return f"Gemini returned an error ({status})."


# ---------------------------------------------------------------- Ollama (free, local)

class OllamaChatModel:
    """Free models running on your computer through Ollama (https://ollama.com).

    Ollama's chat API streams one JSON object per line, like:
      {"message": {"role": "assistant", "content": "Hel"}, "done": false}
      {"message": {"role": "assistant", "content": "lo"}, "done": false}
      {"done": true, "done_reason": "stop", ...}
    """

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport  # tests pass a fake transport here
        self.model_name = settings.ollama_model
        self.last_usage = (0, 0)

    async def stream_answer(self, system: str, messages: list[dict]) -> AsyncIterator[str]:
        model = self.settings.ollama_model
        body = {
            "model": model,
            # Ollama takes the system prompt as the first message.
            "messages": [{"role": "system", "content": system}, *messages],
            "stream": True,
        }
        # Big read timeout: the first request loads the model into memory, which can be slow.
        timeout = httpx.Timeout(300.0, connect=5.0)

        try:
            async with httpx.AsyncClient(
                base_url=self.settings.ollama_url, timeout=timeout, transport=self.transport
            ) as client:
                async with client.stream("POST", "/api/chat", json=body) as response:
                    if response.status_code == 404:
                        raise LLMError(f"Model '{model}' is not downloaded. Run:  ollama pull {model}")
                    if response.status_code != 200:
                        raise LLMError(f"Ollama returned an error ({response.status_code}).")

                    done_reason = None
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        if "error" in chunk:
                            raise LLMError(f"Ollama error: {chunk['error']}")
                        text = chunk.get("message", {}).get("content", "")
                        if text:
                            yield text
                        if chunk.get("done"):
                            self.last_usage = (chunk.get("prompt_eval_count", 0), chunk.get("eval_count", 0))
                            done_reason = chunk.get("done_reason")
                            break

        except httpx.ConnectError:
            raise LLMError("Ollama is not running. Open the Ollama app, or run:  ollama serve") from None
        except httpx.TimeoutException:
            raise LLMError("Ollama took too long to answer. Try a smaller model.") from None

        if done_reason == "length":
            yield "\n\n[Answer was cut off because it was too long.]"

    async def generate_json(self, system: str, user: str, schema: dict, media: list[dict] | None = None) -> str:
        """Structured output: Ollama's `format` field forces JSON that matches `schema`.
        Photos only work with a vision model (e.g. OLLAMA_MODEL=llama3.2-vision)."""
        model = self.settings.ollama_model
        user_msg: dict = {"role": "user", "content": user}
        if media:
            if any(not m["mime_type"].startswith("image/") for m in media):
                raise LLMError("Ollama can't hear audio here. Use Gemini for voice.")
            user_msg["images"] = [m["data"] for m in media]
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, user_msg],
            "format": schema,
            "stream": False,
            "options": {"temperature": 0},  # same input -> (almost) same output
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.ollama_url,
                timeout=httpx.Timeout(300.0, connect=5.0),
                transport=self.transport,
            ) as client:
                response = await client.post("/api/chat", json=body)
        except httpx.ConnectError:
            raise LLMError("Ollama is not running. Open the Ollama app, or run:  ollama serve") from None
        except httpx.TimeoutException:
            raise LLMError("Ollama took too long to answer. Try a smaller model.") from None

        if response.status_code == 404:
            raise LLMError(f"Model '{model}' is not downloaded. Run:  ollama pull {model}")
        if response.status_code != 200:
            raise LLMError(f"Ollama returned an error ({response.status_code}).")
        data = response.json()
        self.last_usage = (data.get("prompt_eval_count", 0), data.get("eval_count", 0))
        return data.get("message", {}).get("content", "")

    async def transcribe(self, audio_b64: str, mime_type: str) -> str:
        raise LLMError("Voice needs Gemini. Set LLM_PROVIDER=gemini (free key) to use the microphone.")

    async def agent_turn(self, system: str, messages: list[dict], tools: list[dict]) -> AgentReply:
        """Ollama tool calling (OpenAI-like). Small local models are weaker at choosing tools."""
        api_messages = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "tool":
                api_messages.append({"role": "tool", "tool_name": m["name"], "content": json.dumps(m["content"])})
            elif m["role"] == "user":
                api_messages.append({"role": "user", "content": m["content"]})
            else:
                api_messages.append({
                    "role": "assistant",
                    "content": m.get("content", ""),
                    "tool_calls": [{"function": {"name": c["name"], "arguments": c["args"]}} for c in m.get("tool_calls", [])],
                })
        body = {
            "model": self.settings.ollama_model,
            "messages": api_messages,
            "tools": [{"type": "function", "function": t} for t in tools],
            "stream": False,
            "options": {"temperature": 0},
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.ollama_url, timeout=httpx.Timeout(300.0, connect=5.0), transport=self.transport
            ) as client:
                response = await client.post("/api/chat", json=body)
        except httpx.ConnectError:
            raise LLMError("Ollama is not running. Open the Ollama app, or run:  ollama serve") from None
        if response.status_code != 200:
            raise LLMError(f"Ollama returned an error ({response.status_code}).")
        data = response.json()
        self.last_usage = (data.get("prompt_eval_count", 0), data.get("eval_count", 0))
        msg = data.get("message", {})
        calls = [ToolCall(new_call_id(), c["function"]["name"], c["function"].get("arguments") or {}) for c in msg.get("tool_calls") or []]
        return AgentReply(msg.get("content", ""), calls, None)


# ---------------------------------------------------------------- pick one

def create_chat_model(settings: Settings) -> ChatModel:
    """Return the model chosen by LLM_PROVIDER in .env."""
    if settings.llm_provider == "ollama":
        return OllamaChatModel(settings)
    if settings.llm_provider == "gemini":
        return GeminiChatModel(settings)
    return ClaudeChatModel(settings)
