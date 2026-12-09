"""FastAPI System-1 Decision Server for Kaggle 2x T4 GPUs.

Exposes POST /v1/decide compatible with KaggleDecisionHTTPBackend.

Example setup inside a Kaggle Notebook (GPU T4 x2, Internet ON):
    !pip install -q fastapi uvicorn "transformers>=5.19" torch torchvision pillow accelerate
    !python scripts/kaggle_decision_server.py --backend liquid_d1 --model LiquidAI/d1-2B --port 8000 &
    !curl -sL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /tmp/cloudflared && chmod +x /tmp/cloudflared
    !/tmp/cloudflared tunnel --url http://127.0.0.1:8000
Then paste the https://*.trycloudflare.com URL into DECISION_API_URL on the laptop.
"""
from __future__ import annotations

import argparse
import os
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import uvicorn

app = FastAPI(title="OMOP Harmonization System-1 Decision Server")
_RUNNER: Any = None
_MODEL_NAME: str = ""
_BACKEND_TYPE: str = ""


class DecideRequest(BaseModel):
    model: str | None = None
    state: str
    questions: dict[str, dict[str, Any]]


def _load_runner(backend: str, model_id: str) -> None:
    global _RUNNER, _MODEL_NAME, _BACKEND_TYPE
    _BACKEND_TYPE = backend
    _MODEL_NAME = model_id
    if backend == "liquid_d1":
        import torch
        from transformers import AutoModel

        device = "cuda" if torch.cuda.is_available() else "cpu"
        cap_major = torch.cuda.get_device_capability(0)[0] if torch.cuda.is_available() else 0
        dtype = torch.float32 if device == "cpu" else (torch.bfloat16 if cap_major >= 8 else torch.float16)
        _RUNNER = AutoModel.from_pretrained(model_id, trust_remote_code=True, dtype=dtype).to(device).eval()
    elif backend == "qev":
        from qev.engine import DecisionEngine

        _RUNNER = DecisionEngine(model_id, device="cuda:0")
    else:
        raise ValueError(f"Unsupported backend: {backend!r}")


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "backend": _BACKEND_TYPE, "model": _MODEL_NAME}


@app.post("/v1/decide")
def decide(req: DecideRequest) -> dict[str, Any]:
    if _RUNNER is None:
        raise HTTPException(status_code=503, detail="Decision model not loaded yet")

    t0 = time.perf_counter()
    formatted = {
        qname: {
            "type": q.get("type", "choice"),
            "instructions": q.get("instructions", ""),
            "criteria": q.get("criteria") or {opt: opt for opt in q.get("options", [])},
        }
        for qname, q in req.questions.items()
    }

    input_tokens = len(req.state) // 4
    if _BACKEND_TYPE == "liquid_d1":
        import torch

        with torch.no_grad():
            raw_out = _RUNNER.system_one(req.state, formatted)
        answers = raw_out.get("answers", raw_out) if isinstance(raw_out, dict) else {}
        usage = raw_out.get("usage", {}) if isinstance(raw_out, dict) else {}
        input_tokens = int(usage.get("input_tokens", input_tokens))
    else:
        from qev.schema import SystemOneRequest

        resp, _ = _RUNNER.decide(SystemOneRequest(state=req.state, questions=formatted))
        answers = getattr(resp, "answers", resp) or {}

    results: dict[str, Any] = {}
    for qname, item in answers.items():
        if isinstance(item, dict):
            probs = item.get("probabilities") or item.get("probs") or {}
            results[qname] = {
                "choice": item.get("choice") or item.get("answer"),
                "confidence": item.get("confidence"),
                "probabilities": {str(k): float(v) for k, v in probs.items()},
            }
        elif hasattr(item, "probabilities") or hasattr(item, "choice"):
            probs = getattr(item, "probabilities", None) or {}
            results[qname] = {
                "choice": getattr(item, "choice", None) or getattr(item, "answer", None),
                "confidence": getattr(item, "confidence", None),
                "probabilities": {str(k): float(v) for k, v in probs.items()},
            }
        else:
            results[qname] = {"choice": str(item), "probabilities": {}}

    return {
        "model": _MODEL_NAME,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        "input_tokens": input_tokens,
        "results": results,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=("liquid_d1", "qev"), default=os.getenv("KAGGLE_DECISION_BACKEND", "liquid_d1"))
    ap.add_argument("--model", default=os.getenv("KAGGLE_DECISION_MODEL", "LiquidAI/d1-2B"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()

    _load_runner(args.backend, args.model)
    print(f"Ready: backend={args.backend}, model={args.model} on http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
