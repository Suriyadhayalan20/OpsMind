"""Step 8b: turn the generated tickets into chat-format training files.

Each example = system instruction + customer ticket -> the correct JSON answer:
    {"messages": [{"role": "system", ...}, {"role": "user", "content": "<ticket>"}, {"role": "assistant", "content": "{json}"}]}

Output (finetune/data/):
    train.jsonl  90% of generated tickets   (the student learns from these)
    val.jsonl    10% of generated tickets   (checked during training, to spot overfitting)
    test.jsonl   our 24 hand-written tickets (data/eval/tickets.jsonl) - NEVER trained on, the fair final exam

The small model only predicts the labels (no summary) - a simpler job that small models can do well.

    python -m finetune.prepare_data
"""

import json
import random
from collections import defaultdict

from app.classifier import categories_for
from app.config import BASE_DIR, Settings
from app.industries import load_industries

DATA = BASE_DIR / "finetune" / "data"


def system_prompt(industry) -> str:
    cats = ", ".join(categories_for(industry))
    return (
        f"Classify the {industry.name} customer ticket. Reply with JSON only: "
        f'{{"category": one of [{cats}], "priority": low|medium|high|urgent, '
        f'"sentiment": positive|neutral|negative, "needs_human": true|false}}. '
        "Priority by impact, not anger: urgent = fraud/hacked/safety; high = blocked now or deadline in 1-2 days; "
        "medium = can wait a few days; low = question."
    )


def example(industry, text: str, labels: dict) -> dict:
    answer = {k: labels[k] for k in ("category", "priority", "sentiment", "needs_human")}
    return {"messages": [
        {"role": "system", "content": system_prompt(industry)},
        {"role": "user", "content": text},
        {"role": "assistant", "content": json.dumps(answer)},
    ]}


def main() -> None:
    industries = load_industries(Settings().industries_dir)
    rows = [json.loads(x) for x in (DATA / "generated.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    # Split per (industry, category) so every group is in both train and val.
    groups = defaultdict(list)
    for r in rows:
        groups[(r["industry"], r["category"])].append(r)
    rng = random.Random(42)
    train, val = [], []
    for items in groups.values():
        rng.shuffle(items)
        cut = max(1, len(items) // 10)
        val += items[:cut]
        train += items[cut:]
    rng.shuffle(train)

    exam = [json.loads(x) for x in (BASE_DIR / "data" / "eval" / "tickets.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    test = []
    for t in exam:
        # The exam has no sentiment label; keep the fields we can grade.
        test.append({**example(industries[t["industry"]], t["text"],
                               {"category": t["category"], "priority": t["priority"], "sentiment": "neutral",
                                "needs_human": t["needs_human"]}), "grade": ["category", "priority", "needs_human"]})

    for name, items in [("train", train), ("val", val)]:
        out = [example(industries[r["industry"]], r["text"], r) for r in items]
        (DATA / f"{name}.jsonl").write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in out) + "\n", encoding="utf-8")
    (DATA / "test.jsonl").write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in test) + "\n", encoding="utf-8")
    print(f"train {len(train)}  val {len(val)}  test {len(test)}  -> {DATA.relative_to(BASE_DIR)}")


if __name__ == "__main__":
    main()
