"""Step 7 tests: photo and voice input (fake AI, tiny fake files)."""

import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import AgentReply, GeminiChatModel, LLMError, OllamaChatModel
from app.main import app, get_chat_model, get_retriever
from app.multimodal import MAX_IMAGE_BYTES, MediaInput, PhotoAnalysis, check_media

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 100).decode()
PHOTO = {"what_is_in_photo": "a mixer jar with a crack", "is_document": False, "document_text": "",
         "damage_visible": True, "damage_type": "cracked jar", "severity": "moderate",
         "matches_customer_story": "yes", "summary": "Cracked mixer jar."}


def run(coro):
    return asyncio.run(coro)


# ---------- input checks ----------

def test_check_media_accepts_png_and_strips_codec():
    assert check_media(MediaInput(mime_type="image/png", data=PNG), "image")["mime_type"] == "image/png"
    audio = check_media(MediaInput(mime_type="audio/webm;codecs=opus", data=PNG), "audio")
    assert audio["mime_type"] == "audio/webm"


@pytest.mark.parametrize("mime,data,kind,msg", [
    ("image/gif", PNG, "image", "Unsupported"),
    ("image/png", "not base64!!", "image", "not valid base64"),
    ("image/png", "", "image", "empty"),
    ("audio/wav", PNG, "image", "Unsupported"),
])
def test_check_media_rejects_bad_input(mime, data, kind, msg):
    with pytest.raises(ValueError, match=msg):
        check_media(MediaInput(mime_type=mime, data=data), kind)


def test_check_media_rejects_big_files():
    big = base64.b64encode(b"0" * (MAX_IMAGE_BYTES + 1)).decode()
    with pytest.raises(ValueError, match="too big"):
        check_media(MediaInput(mime_type="image/jpeg", data=big), "image")


def test_photo_analysis_text():
    text = PhotoAnalysis(**PHOTO).as_text()
    assert "Visible damage: cracked jar (moderate)" in text and "Matches the customer's story: yes" in text


# ---------- providers send the media ----------

def capture(reply: dict):
    seen: dict = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=reply)

    return seen, httpx.MockTransport(handler)


def test_gemini_sends_photo_inline_and_transcribes():
    seen, transport = capture({"candidates": [{"content": {"parts": [{"text": json.dumps({"text": "hello there"})}]}}]})
    model = GeminiChatModel(Settings(gemini_api_key="k"), transport=transport)
    assert run(model.transcribe(PNG, "audio/wav")) == "hello there"
    parts = seen["body"]["contents"][0]["parts"]
    assert parts[0]["inlineData"] == {"mimeType": "audio/wav", "data": PNG}


def test_ollama_photo_goes_in_images_and_audio_is_refused():
    seen, transport = capture({"message": {"content": json.dumps(PHOTO)}})
    model = OllamaChatModel(Settings(), transport=transport)
    run(model.generate_json("s", "u", {}, media=[{"mime_type": "image/png", "data": PNG}]))
    assert seen["body"]["messages"][1]["images"] == [PNG]
    with pytest.raises(LLMError, match="Gemini"):
        run(model.transcribe(PNG, "audio/wav"))


# ---------- API ----------

class FakeModel:
    """Answers the photo question first, then whatever comes next."""

    def __init__(self, *json_replies, agent_reply=None):
        self.replies = list(json_replies)
        self.agent_reply = agent_reply
        self.agent_messages = None
        self.media_seen = None

    async def generate_json(self, system, user, schema, media=None):
        if media:
            self.media_seen = media
        return json.dumps(self.replies.pop(0))

    async def agent_turn(self, system, messages, tools):
        self.agent_messages = messages
        return self.agent_reply

    async def transcribe(self, audio_b64, mime_type):
        return "how many leaves?"


@pytest.fixture
def use(monkeypatch):
    old = dict(app.dependency_overrides)

    def _use(model):
        app.dependency_overrides[get_chat_model] = lambda: model
        app.dependency_overrides[get_retriever] = lambda: None

    yield _use
    app.dependency_overrides.clear()
    app.dependency_overrides.update(old)


IMG = {"mime_type": "image/png", "data": PNG}


def test_photo_route(use):
    model = FakeModel(PHOTO)
    use(model)
    res = TestClient(app).post("/api/photo", json={"industry_id": "ecommerce", "image": IMG, "text": "broken"})
    assert res.status_code == 200 and res.json()["damage_type"] == "cracked jar"
    assert model.media_seen[0]["mime_type"] == "image/png"


def test_classify_with_photo_adds_what_was_seen(use):
    ticket = {"category": "damaged_product", "priority": "medium", "sentiment": "negative", "summary": "s", "needs_human": False}
    use(FakeModel(PHOTO, ticket))
    res = TestClient(app).post("/api/classify", json={"industry_id": "ecommerce", "text": "it arrived broken", "image": IMG})
    assert res.status_code == 200
    assert res.json()["photo"]["severity"] == "moderate"


def test_agent_with_photo_puts_analysis_in_the_message(use):
    model = FakeModel(PHOTO, agent_reply=AgentReply("I see the cracked jar."))
    use(model)
    res = TestClient(app).post("/api/agent", json={"industry_id": "ecommerce", "image": IMG,
                                                   "messages": [{"role": "user", "content": "refund please"}]})
    assert res.status_code == 200 and res.json()["photo"]["damage_visible"] is True
    user_msg = next(m for m in model.agent_messages if m["role"] == "user")
    assert "Visible damage: cracked jar" in user_msg["content"]


def test_transcribe_route_and_bad_type(use):
    use(FakeModel())
    client = TestClient(app)
    assert client.post("/api/transcribe", json={"audio": {"mime_type": "audio/wav", "data": PNG}}).json() == {"text": "how many leaves?"}
    assert client.post("/api/transcribe", json={"audio": {"mime_type": "video/mp4", "data": PNG}}).status_code == 422
