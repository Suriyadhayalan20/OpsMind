# 🎬 3-minute demo video script

Record with **Windows + Alt + R** (Xbox Game Bar) or OBS. Start the app first, with the RAG index built.
Speak slowly. Each scene: what to click → what to say.

| Time | Screen | Say |
|---|---|---|
| 0:00-0:15 | GitHub README (top) | "This is OpsMind, an AI assistant platform I built for banking, e-commerce, HR, and insurance. One codebase - each industry is one config file." |
| 0:15-0:45 | `/` Chat → HR → "How many casual leaves do I get?" | "It answers from the company's documents and shows the source. Without documents it guessed 5 - the real answer is 12. With RAG, correct answers went from 19% to 100% on my test set." Then ask "What is the dress code?" → "If it's not in the documents, it says so instead of guessing." |
| 0:45-1:20 | `/agent` → Banking → "What is my EMI for a 5 lakh loan at 10% for 5 years?" then "I lost my card ending 4321, please block it." | "The agent uses tools - the EMI comes from a calculator, not the AI's guess. Blocking a card changes data, so it waits for my approval." Click **Approve**. |
| 1:20-1:45 | `/agent` → E-commerce → attach a photo + "My mixer from OD1002 arrived broken, I want a refund" | "It checks the photo. If the photo doesn't match the story, it asks for a clearer one instead of starting a refund." |
| 1:45-2:05 | Chat → 🎤 mic → speak a question → 🔊 | "Voice input and read-aloud, for customers who prefer speaking." |
| 2:05-2:25 | `/classify` → paste "Someone used my card for 20,000 rupees!" | "Tickets are sorted automatically - fraud, urgent, needs a human. Better prompts took priority accuracy from 62% to 83%." |
| 2:25-2:45 | `/metrics` | "Every AI call is tracked: tokens, cost, speed, errors - and private data like card numbers is hidden before it reaches the model." |
| 2:45-3:00 | GitHub Actions tab (green ✓) + `docs/decisions.md` | "119 tests run on every push, and every design decision is written down with real numbers. Thanks for watching!" |

**Before recording:** clear the chat, close other tabs, zoom the browser to 110-125%, and do one full practice run.
Upload to LinkedIn natively, or to YouTube (unlisted) and link it in the README.
