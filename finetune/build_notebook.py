"""Builds finetune/finetune_classifier.ipynb (a Google Colab notebook).

Writing the notebook from Python keeps it readable in git and easy to change.
    python -m finetune.build_notebook
"""

import json

from app.config import BASE_DIR

OUT = BASE_DIR / "finetune" / "finetune_classifier.ipynb"


def md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(keepends=True)}


def code(text: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": text.strip("\n").splitlines(keepends=True)}


CELLS = [
    md("""
# 🎓 OpsMind Step 8 - Fine-tune a small AI to sort tickets

**Goal:** teach a small free model (Qwen2.5 1.5B) to classify support tickets like the big Gemini model does,
then compare: accuracy, speed, and cost.

**How to run:** Google Colab → *Runtime → Change runtime type → T4 GPU* → *Runtime → Run all*. About 10-15 minutes.

**Words:**
- **Fine-tuning** = extra training on OUR examples, so the model learns OUR job. 🎓
- **LoRA** = instead of changing all 1.5 billion numbers, we train small "add-on" layers (~1% of the size).
  Much faster, fits a free GPU, and the add-on file is only a few MB.
- **Train / val / test** = study material / practice test during training / final exam (never studied).
"""),
    code("""
!pip -q install "transformers>=4.46" "peft>=0.13" "datasets>=3.0" "accelerate>=1.0"
!git clone -q https://github.com/Suriyadhayalan20/OpsMind.git
"""),
    code("""
import json, re, time, torch
from datasets import Dataset
from transformers import AutoTokenizer, AutoModelForCausalLM, TrainingArguments, Trainer, DataCollatorForSeq2Seq
from peft import LoraConfig, get_peft_model

MODEL_ID = "Qwen/Qwen2.5-1.5B-Instruct"   # small, free, good at following a format
DATA = "OpsMind/finetune/data"

def load(name):
    return [json.loads(l) for l in open(f"{DATA}/{name}.jsonl", encoding="utf-8") if l.strip()]

train_rows, val_rows, test_rows = load("train"), load("val"), load("test")
print(len(train_rows), "train |", len(val_rows), "val |", len(test_rows), "test (never trained on)")
print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else "⚠️ No GPU - Runtime > Change runtime type > T4 GPU")
"""),
    code("""
tok = AutoTokenizer.from_pretrained(MODEL_ID)
model = AutoModelForCausalLM.from_pretrained(MODEL_ID, torch_dtype=torch.float16, device_map="auto")
model.config.use_cache = False
"""),
    md("""
## 1️⃣ The exam BEFORE training (baseline)
We ask the plain model to classify the 24 exam tickets and count how many it gets right.
"""),
    code("""
def ask(m, row, max_new_tokens=60):
    prompt = tok.apply_chat_template(row["messages"][:2], tokenize=False, add_generation_prompt=True)
    ids = tok(prompt, return_tensors="pt").to(m.device)
    with torch.no_grad():
        out = m.generate(**ids, max_new_tokens=max_new_tokens, do_sample=False, pad_token_id=tok.eos_token_id)
    return tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)

def parse(text):
    found = re.search(r"\\{.*\\}", text, re.S)
    try:
        return json.loads(found.group(0)) if found else None
    except json.JSONDecodeError:
        return None

def exam(m, rows, title):
    m.eval()
    fields = rows[0].get("grade", ["category", "priority", "needs_human"])
    right = {f: 0 for f in fields}; valid = 0; start = time.time()
    for row in rows:
        truth = json.loads(row["messages"][2]["content"])
        got = parse(ask(m, row))
        if got:
            valid += 1
            for f in fields:
                right[f] += got.get(f) == truth[f]
    secs = (time.time() - start) / len(rows)
    result = {"valid_json": valid / len(rows), **{f: right[f] / len(rows) for f in fields}, "sec_per_ticket": secs}
    print(title, {k: (f"{v:.0%}" if k != "sec_per_ticket" else f"{v:.2f}s") for k, v in result.items()})
    return result

before = exam(model, test_rows, "BEFORE fine-tuning:")
"""),
    md("""
## 2️⃣ Add LoRA and prepare the examples
We only teach the model to write the ANSWER part, so the question part is masked out (label -100 = "don't learn this").
"""),
    code("""
lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
                  target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
model = get_peft_model(model, lora)
for p in model.parameters():          # train the small LoRA layers in float32 (stable with fp16 mixed precision)
    if p.requires_grad:
        p.data = p.data.float()
model.print_trainable_parameters()

def to_features(row):
    prompt = tok.apply_chat_template(row["messages"][:2], tokenize=False, add_generation_prompt=True)
    full = tok.apply_chat_template(row["messages"], tokenize=False)
    ids = tok(full, add_special_tokens=False)["input_ids"]
    n_prompt = len(tok(prompt, add_special_tokens=False)["input_ids"])
    return {"input_ids": ids, "attention_mask": [1] * len(ids), "labels": [-100] * n_prompt + ids[n_prompt:]}

train_ds = Dataset.from_list(train_rows).map(to_features, remove_columns=["messages"])
val_ds = Dataset.from_list(val_rows).map(to_features, remove_columns=["messages"])
print(train_ds)
"""),
    md("""
## 3️⃣ Train
3 passes over 360 examples. Watch **eval_loss**: if it goes UP while training loss goes down, the model is
memorising instead of learning (overfitting).
"""),
    code("""
args = TrainingArguments(
    output_dir="out", num_train_epochs=3, per_device_train_batch_size=8, gradient_accumulation_steps=2,
    learning_rate=2e-4, lr_scheduler_type="cosine", warmup_ratio=0.05, fp16=True,
    logging_steps=10, eval_strategy="epoch", save_strategy="no", report_to="none",
)
trainer = Trainer(model=model, args=args, train_dataset=train_ds, eval_dataset=val_ds,
                  data_collator=DataCollatorForSeq2Seq(tok, padding=True, label_pad_token_id=-100))
start = time.time()
trainer.train()
print(f"Training took {(time.time() - start) / 60:.1f} minutes")
"""),
    md("""
## 4️⃣ The exam AFTER training
"""),
    code("""
after = exam(model, test_rows, "AFTER fine-tuning: ")

print("\\n| | valid JSON | category | priority | needs_human | sec/ticket |")
print("|---|---|---|---|---|---|")
for name, r in [("Qwen 1.5B before", before), ("Qwen 1.5B + LoRA", after)]:
    print(f"| {name} | {r['valid_json']:.0%} | {r['category']:.0%} | {r['priority']:.0%} | {r['needs_human']:.0%} | {r['sec_per_ticket']:.2f} |")
print("| Gemini flash-lite (Step 2, prompt v2) | 100% | 92% | 83% | 96%* | ~3 s incl. network |")
print("* Step 2 measured needs_human on the same 24 tickets.")
"""),
    md("""
## 5️⃣ Save the LoRA add-on
Download `opsmind-classifier-lora.zip` (a few MB). Write your numbers into `docs/decisions.md` in the OpsMind repo.

**Optional - use it in Ollama:** merge the add-on into the model, convert to GGUF with llama.cpp
(`convert_hf_to_gguf.py`), then create an Ollama model with a `Modelfile` (`FROM ./opsmind-classifier.gguf`).
"""),
    code("""
model.save_pretrained("opsmind-classifier-lora")
tok.save_pretrained("opsmind-classifier-lora")
!zip -qr opsmind-classifier-lora.zip opsmind-classifier-lora
try:
    from google.colab import files
    files.download("opsmind-classifier-lora.zip")
except ImportError:
    print("Saved opsmind-classifier-lora.zip")
"""),
]


def main() -> None:
    nb = {"nbformat": 4, "nbformat_minor": 5, "cells": CELLS,
          "metadata": {"accelerator": "GPU", "colab": {"provenance": []},
                       "kernelspec": {"name": "python3", "display_name": "Python 3"}}}
    OUT.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUT.relative_to(BASE_DIR)} ({len(CELLS)} cells)")


if __name__ == "__main__":
    main()
