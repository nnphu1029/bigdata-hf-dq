"""Smoke test script for Kaggle / Colab T4 GPUs (baselabs/elephant-1 & LiquidAI/d1-2B).

Run on Kaggle T4 (enable Internet + GPU T4 x2):
    pip install -q "transformers>=5.19" torch torchvision pillow accelerate
    python benchmark/harmonization/kaggle_t4_smoke.py --model LiquidAI/d1-2B
or (if qev installed for Base Labs elephant-1):
    pip install -q qev
    python benchmark/harmonization/kaggle_t4_smoke.py --model baselabs/elephant-1
"""
from __future__ import annotations

import argparse
import time

SAMPLE_STATE = (
    '{"domain":"Vietnam Heart Failure Registry -> OMOP CDM 5.4",'
    '"columns":['
    '{"col":"pstm","dtype":"numeric","stats":{"min":12,"median":38,"p95":62,"max":74}},'
    '{"col":"cre_ht","dtype":"numeric","stats":{"min":42.0,"median":106.5,"p95":248.0,"max":510.0}},'
    '{"col":"ha_tt","dtype":"integer","stats":{"min":88,"median":126,"p95":162,"max":180}},'
    '{"col":"c04","dtype":"numeric","stats":{"min":2.9,"median":4.3,"p95":5.6,"max":6.4}}'
    "]}"
)

QUESTIONS = {
    "slot::pstm": {
        "type": "choice",
        "instructions": "Which OMOP slot does 'pstm' map to?",
        "options": ["year_of_birth", "meas_lvef", "meas_creatinine", "meas_systolic_bp", "unmapped_ignore"],
    },
    "slot::cre_ht": {
        "type": "choice",
        "instructions": "Which OMOP slot does 'cre_ht' map to?",
        "options": ["meas_lvef", "meas_creatinine", "meas_bnp", "meas_heart_rate", "unmapped_ignore"],
    },
    "unit::cre_ht": {
        "type": "choice",
        "instructions": "What unit is 'cre_ht' using?",
        "options": ["mg/dL", "umol/L", "mmol/L", "%"],
    },
    "slot::c04": {
        "type": "choice",
        "instructions": "Which OMOP slot does 'c04' map to?",
        "options": ["meas_potassium", "meas_creatinine", "meas_lvef", "unmapped_ignore"],
    },
}


def test_liquid_d1(model_id: str) -> None:
    import torch
    from transformers import AutoModel

    device = "cuda" if torch.cuda.is_available() else "cpu"
    # T4 (SM 7.5 Turing) lacks native BF16; use float16 on T4, bfloat16 on newer GPUs.
    cap_major = torch.cuda.get_device_capability(0)[0] if torch.cuda.is_available() else 0
    dtype = torch.float32 if device == "cpu" else (torch.bfloat16 if cap_major >= 8 else torch.float16)
    print(f"Loading {model_id} on {device} ({dtype})...")

    t0 = time.perf_counter()
    model = AutoModel.from_pretrained(model_id, trust_remote_code=True, dtype=dtype).to(device).eval()
    print(f"Loaded in {time.perf_counter() - t0:.1f}s")

    formatted = {}
    for k, q in QUESTIONS.items():
        formatted[k] = {
            "type": q["type"],
            "instructions": q["instructions"],
            "criteria": {opt: opt for opt in q["options"]},
        }

    t1 = time.perf_counter()
    with torch.no_grad():
        out = model.system_one(SAMPLE_STATE, formatted)
    dt_ms = (time.perf_counter() - t1) * 1000
    print(f"Inference time: {dt_ms:.1f} ms | usage={out.get('usage')}")
    if torch.cuda.is_available():
        print(f"Peak VRAM: {torch.cuda.max_memory_allocated() / 1e9:.2f} GB")
    answers = out.get("answers", out) if isinstance(out, dict) else {}
    for k, v in answers.items():
        print(f"  {k}: {v}")


def test_qev(model_id: str) -> None:
    import torch
    from qev.engine import DecisionEngine
    from qev.schema import SystemOneRequest

    print(f"Loading qev DecisionEngine('{model_id}')...")
    t0 = time.perf_counter()
    engine = DecisionEngine(model_id, device="cuda:0")
    print(f"Loaded in {time.perf_counter() - t0:.1f}s")
    formatted = {
        k: {
            "type": q["type"],
            "instructions": q["instructions"],
            "criteria": {opt: opt for opt in q["options"]},
        }
        for k, q in QUESTIONS.items()
    }
    t1 = time.perf_counter()
    resp, _ = engine.decide(SystemOneRequest(state=SAMPLE_STATE, questions=formatted))
    dt_ms = (time.perf_counter() - t1) * 1000
    print(f"Inference time: {dt_ms:.1f} ms")
    if torch.cuda.is_available():
        print(f"Peak VRAM: {torch.cuda.max_memory_allocated() / 1e9:.2f} GB")
    answers = getattr(resp, "answers", resp)
    for k, v in (answers.items() if isinstance(answers, dict) else []):
        print(f"  {k}: {v}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="LiquidAI/d1-2B")
    args = ap.parse_args()
    if "liquid" in args.model.lower() or "d1-" in args.model.lower():
        test_liquid_d1(args.model)
    else:
        test_qev(args.model)


if __name__ == "__main__":
    main()
