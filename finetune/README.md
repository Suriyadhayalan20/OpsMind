# 🎓 Step 8 - Fine-tune a small model to sort tickets

**Idea:** a big "teacher" model (Gemini) writes labeled examples → a small free "student" model (Qwen2.5 1.5B)
learns from them with **LoRA** → we compare accuracy, speed, and cost on the same exam.

| File | What it does |
|---|---|
| `generate_data.py` | Gemini writes 384 labeled tickets (16 per industry × category) → `data/generated.jsonl` |
| `prepare_data.py` | Chat-format files: `train.jsonl` (360), `val.jsonl` (24), `test.jsonl` (our 24 hand-written exam tickets - never trained on) |
| `build_notebook.py` | Builds the Colab notebook |
| `finetune_classifier.ipynb` | **Run this in Google Colab** (free T4 GPU): exam before → LoRA training → exam after → save |

## Run it
1. Open [Google Colab](https://colab.research.google.com) → *File → Upload notebook* → `finetune_classifier.ipynb`
   (or open it from GitHub: *File → Open notebook → GitHub* → `Suriyadhayalan20/OpsMind`).
2. *Runtime → Change runtime type → T4 GPU*.
3. *Runtime → Run all* (about 10-15 minutes).
4. Write the results table into `docs/decisions.md` (decision 014 has a place for it).

## Make new data (optional)
```powershell
python -m finetune.generate_data      # uses your Gemini key, ~25 calls
python -m finetune.prepare_data
python -m finetune.build_notebook
```

## Honest notes
- The training data is **synthetic** (written by Gemini). Some labels are debatable - e.g. "TV screen cracked" was
  labeled *high*, our rules say *medium*. Real company tickets would be better.
- The student predicts labels only (no summary) - a simpler job that a 1.5B model can learn.
- The training was **not run on the computer where this was built** (no GPU). The notebook code was checked
  for valid Python only. Expect to fix small library-version issues when you run it.
