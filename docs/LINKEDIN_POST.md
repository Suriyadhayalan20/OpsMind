# LinkedIn post (draft - edit it in your own words before posting)

---

I built OpsMind, an AI assistant platform for banks, e-commerce, HR, and insurance, to learn AI engineering
end to end. 🧠

The most useful lesson: **measure everything.**

📚 **RAG:** without company documents, the AI confidently invented a fixed-deposit rate and said "free delivery
over $50" (our rule was ₹499). With retrieval + grounded prompts, correct answers went from **19% → 100%** on my
test set, and it now says "I don't have that information" instead of guessing.

🏷️ **Prompt engineering:** my ticket classifier thought "angry customer = urgent". One rule - *decide by impact,
not anger* - lifted priority accuracy from **62% → 83%**.

🔍 **Not every feature earns its place:** I built hybrid search (BM25 + embeddings) and follow-up query rewriting.
My eval showed no gain on my data, so they stay switched off. Evidence over hype.

🤖 **Agent:** 12 tools (EMI calculator, order tracking, refunds, leave...) - and any action that changes data waits
for a human to click Approve. The same tools are available to other AI apps through an MCP server.

🛡️ **Safety & cost:** PII masking before text reaches the model, red-team tests (8/8), an LLM judge, token/cost
metrics, and 119 tests running in GitHub Actions.

Code + every decision with numbers: https://github.com/Suriyadhayalan20/OpsMind

What would you add next? 👇

#AIEngineering #RAG #LLM #GenerativeAI #Python #FastAPI #MCP #MachineLearning

---

**Tips:** add a 30-60 second screen recording (see `DEMO_SCRIPT.md`), post on a weekday morning, and reply to every comment.
