# 📄 OpsMind on your resume

Every number below comes from `docs/decisions.md`. Only use numbers you can explain.
**Before an interview, re-run the evals** - results change a little between runs, and you should quote your latest run.

## Project block (copy into the Projects section)

**OpsMind - Multi-Industry Multimodal Agentic AI Platform** | Python, FastAPI, RAG, LLM agents, MCP, Docker
[github.com/Suriyadhayalan20/OpsMind](https://github.com/Suriyadhayalan20/OpsMind)

- Built an AI assistant platform for 4 industries (banking, e-commerce, HR, insurance) where each industry is
  one YAML config; supports Claude, Gemini, and local Ollama models behind a single provider interface.
- Implemented RAG from scratch (section chunking, Gemini embeddings, cosine search, grounded prompts with
  citations); raised correct answers from **19% to 100%** on a 16-question eval, with **0% hallucination** per an
  LLM judge and correct "I don't know" on **4/4** out-of-scope questions.
- Improved an LLM ticket classifier's priority accuracy from **62% to 83%** (category **83% → 92%**) via
  error analysis and prompt engineering, using JSON-schema structured output with Pydantic validation and retry.
- Built a tool-using agent (12 tools: EMI, loan eligibility, orders, refunds, leave, claims) with human approval
  for write actions; **100%** right-tool / task success on 10 scenarios; exposed the same tools via an **MCP server**.
- Added multimodal input: photo damage checks that flag photos not matching the customer's claim, and
  speech-to-text voice input.
- Set up evaluation and safety: LLM-as-a-judge, 8-case red-team suite (**8/8**), PII masking (cards with Luhn
  check, Aadhaar, PAN, OTP), rate limiting, per-call token/cost/latency metering, model routing with fallback,
  119 automated tests in GitHub Actions, Docker + Render deploy.

## Short version (if space is tight)
- Built OpsMind, a multi-industry RAG + agent platform (FastAPI, Claude/Gemini/Ollama, MCP): RAG raised correct
  answers from 19% to 100% on an eval set; prompt engineering lifted classifier priority accuracy 62% → 83%;
  agent with 12 tools and human approval scored 100% on tool selection; 119 tests in CI.

## Skills line
Python · FastAPI · Pydantic · LLM APIs (Claude, Gemini) · Ollama · RAG · Embeddings · Vector search · BM25 ·
Prompt engineering · Structured output · Function/tool calling · AI agents · MCP · LLM evaluation (LLM-as-judge) ·
LoRA fine-tuning (PEFT) · PII masking · pytest · GitHub Actions · Docker · SQLite · Git

## Be ready to explain (top interview questions)
1. Why RAG instead of fine-tuning for policies? → `learning-notes.md` C43
2. How do you know your RAG works? Show the 19% → 100% eval and the judge. → C23, C33
3. Why did hybrid search stay off? (evidence beat hype) → C31
4. How do you stop the agent doing something harmful? (approval, allow-list, step limit) → C38
5. What can go wrong with an LLM judge? → C33
6. How do you control cost? (metering, routing, caching ideas) → C45, C46

## Honest framing
This is a **personal learning project**, built step by step with an AI coding assistant. In interviews, say so if
asked, and focus on the decisions and numbers you understand. Fine-tuning results: fill in after running the
Colab notebook (decision 014) - don't quote numbers you haven't produced.
