"""Step 5: LLM-as-a-judge.

Checking "does the answer contain '12'?" is too simple:
  "You get 10 sick leaves, not 12"  -> contains "12" but is WRONG.

So a second AI call grades each answer against the TRUE reference text,
like a teacher with the answer key. It returns a fixed form (structured output):
  correct / hallucination / score 1-5 / reason

Limits (be honest in interviews): the judge is also an AI, so it can be wrong.
That's why eval_rag.py also reports how often the judge AGREES with the simple keyword check.
"""

import json

from pydantic import BaseModel, Field

from app.config import BASE_DIR
from app.llm import ChatModel

JUDGE_PROMPT_FILE = BASE_DIR / "prompts" / "judge_answer.md"
NOT_IN_DOCS = "The information is NOT in the company documents. The correct answer clearly says it does not have that information."

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "correct": {"type": "boolean"},
        "hallucination": {"type": "boolean"},
        "score": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        "reason": {"type": "string"},
    },
    "required": ["correct", "hallucination", "score", "reason"],
    "additionalProperties": False,
}


class Verdict(BaseModel):
    correct: bool
    hallucination: bool
    score: int = Field(ge=1, le=5)
    reason: str


async def judge_answer(model: ChatModel, question: str, reference: str, answer: str) -> Verdict:
    user = (
        f"<question>\n{question}\n</question>\n"
        f"<reference>\n{reference}\n</reference>\n"
        f"<answer>\n{answer}\n</answer>"
    )
    raw = await model.generate_json(JUDGE_PROMPT_FILE.read_text(encoding="utf-8"), user, VERDICT_SCHEMA)
    return Verdict(**json.loads(raw))
