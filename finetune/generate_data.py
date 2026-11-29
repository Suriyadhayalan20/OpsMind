"""Step 8a: make training data for fine-tuning (a big "teacher" AI writes examples for a small "student" AI).

We ask Gemini to write realistic customer tickets WITH the correct labels, for every industry and category.
Then prepare_data.py turns them into training files.

The 24 tickets in data/eval/tickets.jsonl are NEVER used for training - they stay our fair final exam.

    python -m finetune.generate_data            # ~25 Gemini calls, a few minutes on the free plan
"""

import argparse
import asyncio
import json
import sys

from app.classifier import PRIORITIES, SENTIMENTS, categories_for
from app.config import BASE_DIR, Settings
from app.industries import load_industries
from app.llm import LLMError, create_chat_model

OUT = BASE_DIR / "finetune" / "data" / "generated.jsonl"
EVAL_FILE = BASE_DIR / "data" / "eval" / "tickets.jsonl"

SYSTEM = """You write realistic customer support tickets for training a classifier.
Write like real Indian customers: short or long, polite or angry, some with small spelling mistakes, some Hinglish words.
Every ticket must be different. Never copy the examples you are shown. Include names of products, amounts, dates where natural.
Each ticket gets the CORRECT labels using these definitions:
priority: urgent = fraud, money taken by unknown person, hacked account, safety risk; high = customer blocked right now or deadline in 1-2 days;
medium = real problem that can wait a few days; low = general question. Anger alone does NOT raise priority.
sentiment: negative = angry/upset/worried; neutral = just asking; positive = happy/thankful.
needs_human: true for fraud, legal threats, safety risk, asking for a human, or very angry."""


def schema(categories: list[str]) -> dict:
    item = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "category": {"type": "string", "enum": categories},
            "priority": {"type": "string", "enum": PRIORITIES},
            "sentiment": {"type": "string", "enum": SENTIMENTS},
            "needs_human": {"type": "boolean"},
        },
        "required": ["text", "category", "priority", "sentiment", "needs_human"],
        "additionalProperties": False,
    }
    return {"type": "object", "properties": {"tickets": {"type": "array", "items": item}},
            "required": ["tickets"], "additionalProperties": False}


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-category", type=int, default=16)
    parser.add_argument("--delay", type=float, default=5.0)
    args = parser.parse_args()

    settings = Settings()
    model = create_chat_model(settings)
    industries = load_industries(settings.industries_dir)
    eval_texts = {json.loads(x)["text"].lower() for x in EVAL_FILE.read_text(encoding="utf-8").splitlines() if x.strip()}

    OUT.parent.mkdir(parents=True, exist_ok=True)
    seen, rows = set(), []
    for industry in industries.values():
        cats = categories_for(industry)
        for cat in cats:
            desc = industry.ticket_categories.get(cat, "nothing in the list fits")
            user = (f"Industry: {industry.name}. Write {args.per_category} different tickets for category '{cat}' ({desc}).\n"
                    f"Mix priorities (some low, some medium, some high, a few urgent only if it really fits) and sentiments.\n"
                    f"All categories for this industry: {', '.join(cats)}. Label each ticket with the category that truly fits it.")
            try:
                raw = await model.generate_json(SYSTEM, user, schema(cats))
                tickets = json.loads(raw)["tickets"]
            except (LLMError, ValueError, KeyError) as e:
                print(f"⚠️  {industry.id}/{cat}: {e}")
                continue
            kept = 0
            for t in tickets:
                key = t["text"].strip().lower()
                if key in seen or key in eval_texts or len(key) < 10:
                    continue  # no duplicates, never the exam questions
                seen.add(key)
                rows.append({"industry": industry.id, **t})
                kept += 1
            print(f"✅ {industry.id:<10} {cat:<16} +{kept}")
            await asyncio.sleep(args.delay)

    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"\nSaved {len(rows)} tickets to {OUT.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    asyncio.run(main())
