"""Step 5 tests: the AI judge (with a fake model)."""

import asyncio
import json

import pytest

from app.judge import NOT_IN_DOCS, VERDICT_SCHEMA, judge_answer


class FakeJudgeModel:
    def __init__(self, reply: dict):
        self.reply = reply
        self.seen: dict = {}

    async def generate_json(self, system, user, schema):
        self.seen = {"system": system, "user": user, "schema": schema}
        return json.dumps(self.reply)


def test_judge_sends_question_reference_answer_and_parses_verdict():
    model = FakeJudgeModel({"correct": False, "hallucination": True, "score": 1, "reason": "Says 10, reference says 12."})
    v = asyncio.run(judge_answer(model, "Casual leaves?", "Casual leave: 12 days", "You get 10 days."))
    assert v.correct is False and v.hallucination is True and v.score == 1
    assert "<reference>\nCasual leave: 12 days\n</reference>" in model.seen["user"]
    assert "<answer>\nYou get 10 days.\n</answer>" in model.seen["user"]
    assert model.seen["schema"] is VERDICT_SCHEMA
    assert "Do not use your own knowledge" in model.seen["system"]


def test_judge_rejects_bad_score():
    model = FakeJudgeModel({"correct": True, "hallucination": False, "score": 9, "reason": "x"})
    with pytest.raises(ValueError):
        asyncio.run(judge_answer(model, "q", "r", "a"))


def test_not_in_docs_reference_explains_expected_behavior():
    assert "NOT in the company documents" in NOT_IN_DOCS
