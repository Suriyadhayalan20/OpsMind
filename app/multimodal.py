"""Step 7: multimodal - photos and voice.

PHOTO 📷  -> the AI looks at it and fills a fixed form (structured output again):
            what is in it, is there damage, how bad, does it match the customer's story.
            The result is added as TEXT to the ticket / agent message, so every next step
            (classifier, tools, any AI provider) can use it - even models that can't see.

VOICE 🎤  -> the browser records audio -> Gemini writes down what was said -> it goes into the chat box.
SPEAKER 🔊 -> the browser reads answers aloud (free, built into the browser, no server needed).
"""

import base64
import binascii
import json
from typing import Literal

from pydantic import BaseModel

from app.config import BASE_DIR
from app.industries import Industry
from app.llm import ChatModel, LLMError

PHOTO_PROMPT_FILE = BASE_DIR / "prompts" / "analyze_photo.md"

IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp4", "audio/aac", "audio/flac"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB (about 5 minutes of speech)


class MediaInput(BaseModel):
    """A photo or audio file sent as base64 text inside JSON (simple, no file-upload library needed)."""

    mime_type: str
    data: str  # base64


def check_media(media: MediaInput, kind: Literal["image", "audio"]) -> dict:
    """Check type and size. Raises ValueError with a simple message."""
    mime = media.mime_type.split(";")[0].strip().lower()  # "audio/webm;codecs=opus" -> "audio/webm"
    allowed, limit = (IMAGE_TYPES, MAX_IMAGE_BYTES) if kind == "image" else (AUDIO_TYPES, MAX_AUDIO_BYTES)
    if mime not in allowed:
        raise ValueError(f"Unsupported {kind} type '{mime}'. Use one of: {', '.join(sorted(allowed))}")
    try:
        size = len(base64.b64decode(media.data, validate=True))
    except (binascii.Error, ValueError):
        raise ValueError(f"The {kind} data is not valid base64.") from None
    if size == 0:
        raise ValueError(f"The {kind} is empty.")
    if size > limit:
        raise ValueError(f"The {kind} is too big ({size // 1024} KB). Max {limit // (1024 * 1024)} MB.")
    return {"mime_type": mime, "data": media.data}


PHOTO_SCHEMA = {
    "type": "object",
    "properties": {
        "what_is_in_photo": {"type": "string"},
        "is_document": {"type": "boolean"},
        "document_text": {"type": "string"},
        "damage_visible": {"type": "boolean"},
        "damage_type": {"type": "string"},
        "severity": {"type": "string", "enum": ["none", "minor", "moderate", "severe"]},
        "matches_customer_story": {"type": "string", "enum": ["yes", "no", "unclear"]},
        "summary": {"type": "string"},
    },
    "required": ["what_is_in_photo", "is_document", "document_text", "damage_visible", "damage_type",
                 "severity", "matches_customer_story", "summary"],
    "additionalProperties": False,
}


class PhotoAnalysis(BaseModel):
    what_is_in_photo: str
    is_document: bool
    document_text: str
    damage_visible: bool
    damage_type: str
    severity: Literal["none", "minor", "moderate", "severe"]
    matches_customer_story: Literal["yes", "no", "unclear"]
    summary: str

    def as_text(self) -> str:
        """Short text version, added to the ticket or agent message."""
        parts = [f"Photo: {self.what_is_in_photo}."]
        if self.damage_visible:
            parts.append(f"Visible damage: {self.damage_type} ({self.severity}).")
        else:
            parts.append("No visible damage.")
        if self.is_document and self.document_text:
            parts.append(f"Text in photo: {self.document_text}.")
        parts.append(f"Matches the customer's story: {self.matches_customer_story}.")
        return " ".join(parts)


async def analyze_photo(model: ChatModel, industry: Industry, image: dict, customer_text: str = "") -> PhotoAnalysis:
    system = PHOTO_PROMPT_FILE.read_text(encoding="utf-8").replace("{{industry_name}}", industry.name)
    user = f"<customer_message>\n{customer_text or '(no message)'}\n</customer_message>\nDescribe the attached photo."
    raw = await model.generate_json(system, user, PHOTO_SCHEMA, media=[image])
    try:
        return PhotoAnalysis(**json.loads(raw))
    except (ValueError, TypeError) as e:
        raise LLMError("The AI could not describe this photo. Try a clearer photo.") from e
