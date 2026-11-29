"""App settings.

All settings come from environment variables or the .env file.
Never write secrets (like API keys) directly in the code.
"""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    # Which AI to use: "claude" (paid, best), "gemini" (free plan, cloud), or "ollama" (free, your computer)
    llm_provider: Literal["claude", "gemini", "ollama"] = "claude"

    # Claude settings
    anthropic_api_key: str | None = None  # if empty, the SDK reads ANTHROPIC_API_KEY itself
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "medium"  # low | medium | high  (more effort = smarter but slower/costlier)
    llm_max_tokens: int = 16000

    # Gemini settings (free key: https://aistudio.google.com/apikey)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-flash-latest"  # always points to Google's newest fast "Flash" model

    # Ollama settings
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"  # small (3B) model, works on 8-16 GB RAM

    # Where industry config files live (one YAML file = one industry)
    industries_dir: Path = BASE_DIR / "industries"

    # ---- Step 3: RAG ----
    # Embeddings turn text into numbers. Claude has no embedding API, so we use Gemini or Ollama.
    embedding_provider: Literal["gemini", "ollama"] = "gemini"
    gemini_embedding_model: str = "gemini-embedding-001"
    ollama_embedding_model: str = "nomic-embed-text"  # run once:  ollama pull nomic-embed-text
    embedding_dims: int = 768  # length of each number list (Gemini only; Ollama decides itself)
    data_dir: Path = BASE_DIR / "data"  # company files: data/<industry>/*.md
    index_dir: Path = BASE_DIR / "data" / "index"  # built by:  python -m scripts.build_index
    rag_top_k: int = 3  # how many document pieces to give the AI
    rag_min_score: float = 0.55  # ignore pieces less similar than this (0 = unrelated, 1 = same meaning)
    # ---- Step 4: smarter search (both OFF by default - my eval showed no gain on our data, see decisions 010) ----
    rag_search_mode: Literal["vector", "hybrid"] = "vector"  # hybrid = meaning + keywords (BM25) together
    rag_rewrite_followups: bool = False  # turn "and sick leave?" into a full question before searching (+1 AI call)

    # Safety limit: max characters in one user message
    max_message_chars: int = 8000

    # ---- Step 9: safety, cost, routing, protection ----
    mask_pii: bool = True  # hide card numbers, Aadhaar, PAN, phones, emails, OTPs before the AI sees them
    block_prompt_injection: bool = False  # True = refuse messages that look like "ignore your rules" (False = just log)
    routing_enabled: bool = False  # True = cheap model for easy work, strong model for hard work
    cheap_model: str = "gemini-flash-lite-latest"  # for Claude e.g. claude-haiku-5-5
    strong_model: str = "gemini-flash-latest"  # for Claude e.g. claude-opus-5-5
    rate_limit_per_minute: int = 30  # per visitor (IP), protects the free AI quota; 0 = off


settings = Settings()
