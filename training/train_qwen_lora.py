#!/usr/bin/env python3
"""
True QLoRA Fine-Tuning Script for Qwen/Qwen2.5-1.5B-Instruct on SajagGuard AI data.

NOTE: Requires Python 3.11 or 3.12 with CUDA PyTorch and:
  pip install torch transformers datasets peft trl bitsandbytes accelerate

On an NVIDIA RTX 3050 6GB Laptop GPU, 4-bit QLoRA fits comfortably in VRAM.
After training, merge & export to GGUF (via llama.cpp) and import into Ollama with:
  ollama create sajagguard-qwen-ft -f Modelfile.finetuned
"""

from __future__ import annotations

import json
from pathlib import Path

BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
DATA_PATH = Path(__file__).resolve().parent / "sajagguard_train.jsonl"
OUTPUT_DIR = Path(__file__).resolve().parent / "sajagguard_qwen_lora"


def main() -> None:
    try:
        import torch
        from datasets import Dataset
        from peft import LoraConfig
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        from trl import SFTConfig, SFTTrainer
    except ImportError as exc:
        raise SystemExit(
            f"Missing ML dependency: {exc}\n"
            "Install Python 3.11/3.12 + CUDA PyTorch + transformers + datasets + peft + trl + bitsandbytes + accelerate."
        )

    if not DATA_PATH.exists():
        raise SystemExit(f"Dataset not found: {DATA_PATH}. Run: python training/build_dataset.py")

    rows = [json.loads(line) for line in DATA_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def format_row(row):
        text = tokenizer.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=False)
        return {"text": text}

    dataset = Dataset.from_list([format_row(r) for r in rows])

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )
    model = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL,
        quantization_config=bnb_config,
        device_map="auto",
    )

    lora_config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )

    train_args = SFTConfig(
        output_dir=str(OUTPUT_DIR),
        num_train_epochs=2,
        per_device_train_batch_size=2,
        gradient_accumulation_steps=4,
        learning_rate=2e-4,
        fp16=True,
        logging_steps=10,
        save_strategy="epoch",
        max_seq_length=1024,
        dataset_text_field="text",
    )

    trainer = SFTTrainer(
        model=model,
        args=train_args,
        train_dataset=dataset,
        peft_config=lora_config,
        processing_class=tokenizer,
    )
    trainer.train()
    trainer.model.save_pretrained(str(OUTPUT_DIR))
    tokenizer.save_pretrained(str(OUTPUT_DIR))
    print(f"Saved LoRA adapter to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
