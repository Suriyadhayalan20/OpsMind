# 🧠 OpsMind - Multi-Industry Multimodal Agentic AI Platform

One AI platform for many industries. A company adds its files, and people ask
questions by typing, talking, or sending a photo. The AI answers from the files
(showing the source) and can do work like creating a ticket.

**Industries now:** 🛡️ Insurance · 🛒 E-commerce · 👔 HR
**Add a new industry:** add one YAML file in `industries/`. No code change.

---

## ▶️ How to run (Windows)

```powershell
cd d:\Source\opsmind
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

copy .env.example .env      # then open .env and add your ANTHROPIC_API_KEY
uvicorn app.main:app --reload
```

Open **http://localhost:8000**, choose an industry, and ask a question.

### 🆓 Use a free AI instead (Ollama)
1. Install Ollama from **https://ollama.com/download** and open it.
2. Download a small free model (about 2 GB, one time):
   ```powershell
   ollama pull llama3.2
   ```
3. In `.env`, set:
   ```
   LLM_PROVIDER=ollama
   ```
4. Restart the app. Now it uses the free model on your computer.

### ☁️ Use Gemini (free plan, in Google's cloud)
1. Get a free key at **https://aistudio.google.com/apikey** (sign in with Google).
2. In `.env`, set:
   ```
   LLM_PROVIDER=gemini
   GEMINI_API_KEY=your-key
   ```
3. Restart the app. Now it uses Gemini.

The free plan has a limit (some questions per minute and per day). If you hit it, wait a minute.

Switch any time with `LLM_PROVIDER=claude`, `gemini`, or `ollama`.

API docs (auto-made by FastAPI): **http://localhost:8000/docs**

### Run tests
```powershell
pytest -v
```
Tests use a fake AI, so they need no API key and cost nothing.

### Run with Docker
```powershell
docker compose up --build
```

---

## 📁 Folder structure

```
opsmind/
├── app/
│   ├── main.py         # API routes (/api/chat, /api/industries)
│   ├── llm.py          # all AI calls go through here
│   ├── industries.py   # loads industry YAML files
│   └── config.py       # settings from .env
├── industries/         # one YAML file = one industry
├── data/               # company files per industry (RAG) + eval sets
├── prompts/            # prompts as files (classifier, RAG answer)
├── scripts/            # build_index, eval_classifier, eval_rag
├── static/index.html   # simple chat web page
├── tests/              # automatic tests
├── docs/decisions.md   # why you made each choice (interview gold!)
├── Dockerfile
└── docker-compose.yml
```

---

## 🗺️ Roadmap

- [x] **Step 1** - Chat app with streaming, 3 industries, tests, Docker
- [x] **Step 1.5** - Three AI providers: Claude (paid), Gemini (free plan, cloud), Ollama (free, local), switch in `.env`
- [x] **Step 2** - Good prompts + structured output (ticket classifier) - see below
- [x] **Step 3** - RAG: AI reads company files and shows the source - see below
- [x] **Step 4** - Better search: harder test, hybrid search + follow-up rewriting, decided by numbers - see below
- [x] **Step 5** - Evals: AI judge, safety tests, GitHub Actions - see below
- [x] **Step 6** - Agent: 12 tools, human approval for actions, MCP server - see below
- [x] **Step 7** - Multimodal: photo check, voice input, read aloud - see below
- [x] **Step 8** - Fine-tune a small model: data + Colab notebook ready (training runs on a free Colab GPU) - see [finetune/](finetune/README.md)
- [x] **Step 9** - Privacy masking, usage & cost tracking (/metrics), model routing with fallback, rate limit, deploy files - see below
- [ ] **Step 10** - Demo video, blog post

---

## 🛡️ Step 9 - Safety, cost, routing, deploy

| Feature | How |
|---|---|
| 🔒 Privacy | Card numbers, Aadhaar, PAN, phones, emails, OTPs are hidden **before** the AI sees them (`MASK_PII`) |
| 🚩 Injection flag | "ignore your rules" messages are logged; can be blocked (`BLOCK_PROMPT_INJECTION`) |
| 📊 Metrics | **http://localhost:8000/metrics** - calls, tokens, cost, speed (p50/p95), errors, safety events |
| 🔀 Routing | `ROUTING_ENABLED=true`: easy → cheap model, hard → strong model, **falls back** if the strong one is busy |
| 🚦 Rate limit | 30 requests per visitor per minute (`RATE_LIMIT_PER_MINUTE`) |
| 🚀 Deploy | Docker + free Render blueprint - see [docs/DEPLOY.md](docs/DEPLOY.md) |

---

## 📷 Step 7 - Photos and voice

- **📷 Photo:** attach a photo on the Agent or Classifier page. The AI checks what's in it, visible damage,
  and whether it **matches the customer's story** - then the agent/classifier uses that.
- **🎤 Voice:** click the mic on the Chat or Agent page, speak, click again - your words appear in the box.
- **🔊 Read aloud:** click 🔊 next to any answer.

Real test: a wallpaper sent as "my product arrived broken" → *"does NOT match the story"* → ticket marked
*needs a human*, and the agent asks for a clearer photo instead of starting a refund.

---

## 🤖 Step 6 - Agent: tools, human approval, MCP

Open **http://localhost:8000/agent** and try: *"What is my EMI for a 5 lakh loan at 10% for 5 years?"*,
*"Where is my order OD1001?"*, *"I lost my card ending 4321, please block it."* (you'll get Approve / Reject buttons).

```
user → AI → wants a tool? ── no ──→ answer
              │ yes
   READ tool (lookup / calculate) → run → result back to AI → loop
   WRITE tool (block card, refund) → ⏸️ human Approve/Reject → run or skip → result back to AI → loop
```

| | |
|---|---|
| Tools | 12 (`app/tools.py`), chosen per industry in the YAML `tools:` list |
| Agent eval (`python -m scripts.eval_agent`) | right tool **100%**, task success **100%** (10 scenarios) |
| MCP server | `python -m app.mcp_server` - the same tools for any MCP app; try it: `python -m scripts.try_mcp` |

---

## 🧑‍⚖️ Step 5 - Evals: AI judge, safety tests, automatic checks

```powershell
python -m scripts.eval_rag --judge        # answers graded by an AI judge against the true document
python -m scripts.eval_rag --no-rag --judge
python -m scripts.eval_safety             # 8 tricky inputs: injection, private data, OTP, false facts...
```

| | Judge: correct | Judge: made-up facts | Avg score |
|---|---|---|---|
| Without RAG | 25% | 69% | 1.9 / 5 |
| **With RAG** | **100%** | **0%** | **5.0 / 5** |

Safety: **8/8** (was 7/8 - a prompt fix for "correct wrong claims" solved the last one).

**GitHub Actions** ([.github/workflows/ci.yml](.github/workflows/ci.yml)): unit tests run on every push (free, fake AI).
Real AI evals run when started by hand from the Actions tab (needs the `GEMINI_API_KEY` repo secret).

---

## 🔍 Step 4 - Smarter search (measure, then decide)

```powershell
python -m scripts.eval_retrieval     # 32 search questions: direct, paraphrase, keyword, follow-up
```

| Setup | hit@1 | hit@3 | MRR |
|---|---|---|---|
| **vector (default)** | **100%** | **100%** | **1.00** |
| hybrid (meaning + BM25 keywords, RRF) | 97% | 100% | 0.98 |
| hybrid + follow-up rewriting | 97% | 100% | 0.98 |

On our data (59 chunks) the extra methods did **not** help, so they are **off by default** and can be turned on in `.env`:
`RAG_SEARCH_MODE=hybrid`, `RAG_REWRITE_FOLLOWUPS=true`. Details and the reasons: [docs/decisions.md](docs/decisions.md) 010.

---

## 📚 Step 3 - RAG (the AI reads company files)

**Build the index once** (and again after changing files in `data/<industry>/`):
```powershell
python -m scripts.build_index
```
Then restart the app and ask in the chat: *"How many casual leaves do I get?"*
Under the answer you see which files were searched: `📄 Searched: hr/leave_policy.md › Leave types per year (0.71)`

**How it works**
```
Once:   company file -> cut by "## section" (chunks) -> numbers (embeddings) -> data/index/<industry>.json
Ask:    question -> numbers -> 3 closest chunks (cosine similarity) -> prompt -> answer + (Source: file)
```

**Measured** on 16 questions (12 answerable, 4 not in our files) - `python -m scripts.eval_rag` / `--no-rag`:

| | Correct facts | Says "I don't know" when it should | Overall |
|---|---|---|---|
| Without RAG | 25% | 0% (it invented answers) | 19% |
| **With RAG** | **100%** | **100%** | **100%** |

Small, easy test set - see [docs/decisions.md](docs/decisions.md) 008-009 for details and limits.

| File | What it does |
|---|---|
| `app/rag.py` | Chunking, embeddings (Gemini/Ollama), cosine similarity, index, retriever |
| `prompts/rag_answer.md` | Rules: use only the documents, cite source, say "I don't know" |
| `scripts/build_index.py` | Builds `data/index/` |
| `scripts/eval_rag.py` | Measures RAG vs no RAG |

---

## 🏷️ Step 2 - Ticket classifier

Open **http://localhost:8000/classify**, paste a customer message, click **Classify**.
The AI returns a fixed format:
```json
{"category": "fraud", "priority": "urgent", "sentiment": "negative",
 "summary": "Customer reports an unknown Rs 15,000 debit.", "needs_human": true}
```

**Measure accuracy** on 24 labeled tickets:
```powershell
python -m scripts.eval_classifier                    # uses LLM_PROVIDER from .env
python -m scripts.eval_classifier --provider ollama  # compare another AI
```

| Prompt | AI | Category | Priority (exact) | Needs human | Valid JSON | Avg time |
|---|---|---|---|---|---|---|
| v1 | Gemini flash-lite | 83% | 62% | 79% | 83% | 1.5 s |
| **v2** | **Gemini flash-lite** | **92%** | **83%** | **96%** | **100%** | 3.0 s |
| v2 | Ollama llama3.2 (local) | 83% | 71% | 83% | 100% | 9.2 s |

What changed v1 → v2: auto-retry when Gemini is busy, and "decide priority by impact, not by how angry the customer sounds".
Details: [docs/decisions.md](docs/decisions.md) (006, 007).

| File | What it does |
|---|---|
| `prompts/classify_ticket.md` | The prompt (rules + examples) |
| `app/classifier.py` | Builds the prompt, JSON schema, checks the answer, retries |
| `app/llm.py` → `generate_json()` | Structured output for Claude, Gemini, Ollama |
| `industries/*.yaml` → `ticket_categories`, `ticket_examples` | Categories and few-shot examples per industry |
| `data/eval/tickets.jsonl` | 24 tickets with correct answers |
| `scripts/eval_classifier.py` | Measures accuracy |

---

## 📚 What you learn in Step 1

| Concept | Where to look |
|---|---|
| REST API with FastAPI | `app/main.py` |
| Input checking (Pydantic) | `ChatRequest`, `Message` in `app/main.py` |
| Calling an LLM | `app/llm.py` |
| Streaming answers | `stream_answer()` in `app/llm.py` + `ask()` in `static/index.html` |
| System prompt per industry | `industries/*.yaml` |
| Settings and secrets (.env) | `app/config.py`, `.env.example` |
| Error handling | `generate()` in `app/main.py` |
| Dependency injection + fake AI for tests | `get_chat_model` + `tests/test_api.py` |
| Docker | `Dockerfile` |

### ✅ Step 1 homework (do it yourself!)
1. Add a 4th industry: `industries/banking.yaml`. Check it appears in the web page.
2. Write a test that checks the banking industry is listed.
3. Change `LLM_EFFORT` in `.env` to `low` and `high`. Note the speed difference in `docs/decisions.md`.
4. Explain in your own words: what is a system prompt? what is streaming? why do tests use a fake AI?
