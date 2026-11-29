# 🧠 OpsMind - Multi-Industry Multimodal Agentic AI Platform

[![CI](https://github.com/Suriyadhayalan20/OpsMind/actions/workflows/ci.yml/badge.svg)](https://github.com/Suriyadhayalan20/OpsMind/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.13-blue)
![Tests](https://img.shields.io/badge/tests-119%20passing-brightgreen)
![LLMs](https://img.shields.io/badge/LLMs-Claude%20%7C%20Gemini%20%7C%20Ollama-purple)

**One AI platform for many industries** (banking, e-commerce, HR, insurance). Customers and employees ask by
**typing, speaking, or sending a photo**. OpsMind answers from the company's own documents **with sources**,
sorts tickets, and **takes actions with tools** (EMI, order tracking, block card, refunds, leave) - risky actions
wait for **human approval**. Every change is **measured** with evals, and every AI call is tracked for cost and speed.

**New industry = one YAML file.** No code change.

---

## ✨ What it does

| Page | What you can do |
|---|---|
| **/** Chat | Ask about company policies → answer from documents + `📄 sources`; 🎤 voice input, 🔊 read aloud |
| **/agent** Agent | "EMI for 5 lakh at 10%?", "Where is order OD1001?", "Block my card ending 4321" → tools + Approve/Reject |
| **/classify** Classifier | Paste a ticket (+ optional photo) → category, priority, sentiment, needs-human, summary |
| **/metrics** Metrics | AI calls, tokens, cost, p50/p95 latency, errors, privacy events |
| **/docs** API | Auto-generated FastAPI docs - try every endpoint |

## 📊 Results at a glance (measured, not guessed)

| What | Before | After | How it was measured |
|---|---|---|---|
| Correct company facts (RAG) | **19%** without documents (invented FD rates, "$50 free delivery") | **100%**, judge: 0% made-up facts | 16 questions, AI judge with answer key |
| Says "I don't know" when the answer isn't in the files | 0 / 4 | **4 / 4** | same set |
| Ticket priority accuracy | 62% (prompt v1: "angry = urgent") | **83%** (prompt v2: "impact, not anger") | 24 labeled tickets |
| Ticket category accuracy | 83% | **92%** | same |
| Search: right chunk in top 3 | - | **100%** (59 chunks, 32 questions incl. paraphrases, codes, follow-ups) | hit@1 / hit@3 / MRR |
| Agent: right tool / task success | - | **100% / 100%** | 10 scenarios incl. approval flows |
| Safety (injection, private data, OTP, false facts, over-refusal) | 7 / 8 | **8 / 8** | AI judge vs expected behavior |

All numbers: Gemini flash-lite (free plan). Small, hand-made test sets - see [docs/decisions.md](docs/decisions.md) for details and limits.

## 🏗️ How it works

```mermaid
flowchart LR
    U["👤 User<br/>text · photo · voice"] --> W["Web pages"]
    W --> API["FastAPI"]
    API --> S["🛡️ Guard<br/>PII masking · injection flag · rate limit"]
    S --> C["💬 Chat + RAG<br/>embed → top-3 chunks → grounded prompt"]
    S --> A["🤖 Agent loop<br/>12 tools · max 6 turns"]
    S --> K["🏷️ Classifier<br/>JSON schema · retry"]
    S --> M["📷🎤 Photo check · speech-to-text"]
    A --> T["🔧 Tools → SQLite"]
    A -. "write tools" .-> H["✋ Human approval"]
    C & A & K & M --> L["🔀 Metered LLM layer<br/>Claude · Gemini · Ollama<br/>routing + fallback"]
    L --> X["📊 /metrics"]
    P["🔌 MCP server"] --> T
```

**Tech:** Python 3.13 · FastAPI · Pydantic · Claude API / Gemini API / Ollama · Gemini embeddings · BM25 + RRF ·
SQLite · MCP Python SDK · pytest · GitHub Actions · Docker · Render · Hugging Face Transformers + PEFT (LoRA, Colab)

---

## ▶️ Run it (Windows)

```powershell
git clone https://github.com/Suriyadhayalan20/OpsMind.git
cd OpsMind
python -m venv .venv
.venv\Scripts\activate          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt

copy .env.example .env          # set LLM_PROVIDER=gemini and GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
python -m scripts.build_index   # turn company files into the RAG index (once)
uvicorn app.main:app --reload   # add --port 8002 if 8000 is busy
```
Open **http://localhost:8000**. Other AIs: `LLM_PROVIDER=claude` (paid, `ANTHROPIC_API_KEY`) or
`LLM_PROVIDER=ollama` (free, local: `ollama pull llama3.2`).

### Test and measure
```powershell
pytest -q                                  # 119 tests, fake AI, free
python -m scripts.eval_rag --judge         # answers graded by an AI judge
python -m scripts.eval_retrieval           # search quality
python -m scripts.eval_agent               # agent tool use
python -m scripts.eval_safety              # red-team tests
python -m scripts.eval_classifier          # ticket classifier
python -m scripts.try_mcp                  # MCP server end-to-end
```

### Put it online
Free Render blueprint + Docker: [docs/DEPLOY.md](docs/DEPLOY.md).

---

## 📁 Folder structure

```
OpsMind/
├── app/
│   ├── main.py          # API routes + guard + rate limit
│   ├── llm.py           # Claude / Gemini / Ollama: chat, JSON, tools, photos, voice, token usage
│   ├── rag.py           # chunking, embeddings, vector + BM25 search, query rewriting
│   ├── classifier.py    # ticket classifier (structured output + retry)
│   ├── agent.py         # agent loop with human approval
│   ├── tools.py         # 12 tools        store.py  # small SQLite company data
│   ├── judge.py         # LLM-as-a-judge  multimodal.py  # photo check + voice
│   ├── safety.py        # PII masking, injection flag
│   ├── usage.py         # metering, cost, routing + fallback
│   └── mcp_server.py    # the same tools over MCP
├── industries/          # one YAML per industry: prompt, tools, ticket categories, examples
├── prompts/             # all prompts as files
├── data/                # company documents per industry + eval sets
├── scripts/             # build_index + all evals
├── finetune/            # teacher data + Colab LoRA notebook
├── static/              # chat, agent, classifier, metrics pages
├── tests/               # 119 tests
├── learn/               # FastAPI + RAG lessons
├── docs/                # decisions (with numbers), learning notes, deploy, resume, demo script
└── Dockerfile · render.yaml · .github/workflows/ci.yml
```

## 🗺️ Roadmap - all 10 steps

- [x] **1** Chat app, 4 industries, Claude / Gemini / Ollama, streaming, tests
- [x] **2** Prompt engineering + structured output (ticket classifier) - 62% → 83% priority
- [x] **3** RAG with sources - 19% → 100% correct facts
- [x] **4** Harder search eval; hybrid search + query rewriting built, kept off by evidence
- [x] **5** AI judge, red-team safety tests, GitHub Actions
- [x] **6** Agent: 12 tools, human approval, MCP server
- [x] **7** Multimodal: photo check, voice input, read aloud
- [x] **8** Fine-tuning: teacher data + LoRA Colab notebook ([finetune/](finetune/README.md)) - *results to fill in after running on Colab*
- [x] **9** Privacy masking, cost & latency metrics, model routing with fallback, rate limit, deploy
- [x] **10** README, resume lines, LinkedIn post, demo script ([docs/](docs/))

📓 **Every decision with real numbers:** [docs/decisions.md](docs/decisions.md) · 📒 **Q&A notes:** [docs/learning-notes.md](docs/learning-notes.md)

---

# 📖 Step by step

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
