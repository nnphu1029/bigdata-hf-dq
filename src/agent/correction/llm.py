"""Optional LLM layer. The agent works fully offline; with an API key the LLM can

* rewrite the explanation of a deterministic proposal in clearer Vietnamese (never changes ops), and
* for groups that have no deterministic fixer, propose per-record column fixes as structured JSON.

Safety: the LLM never writes SQL. Its ops are re-validated against SCHEMA_SPEC, must refer to
records that really belong to the group, and ``old`` values are always re-read from the database.
Only the minimum evidence (ids, dates, numbers; no free-text identifiers) is sent, max 5 samples.
Same env vars as the harmonizer: LLM_BACKEND, LLM_MODEL, LLM_API_URL, LLM_API_KEY, GOOGLE_AI_STUDIO_API_KEY.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from agent.harmonizer.backends.llm_backends import _extract_json_object
from hf_omop_demo.schema_spec import SCHEMA_SPEC

from .models import PK, FixOp

logger = logging.getLogger(__name__)
MAX_SAMPLES = 5
MAX_LLM_OPS = 200


@dataclass
class LLMAdvice:
    explanation: str = ""
    confidence: float | None = None
    ops: list[dict[str, Any]] | None = None     # raw: {record_id, column, new}
    backend: str = ""


class CorrectionLLM:
    """Thin client for Google AI Studio or any OpenAI-compatible endpoint."""

    def __init__(self, backend: str, model: str, api_key: str, base_url: str = "", timeout: float = 45.0):
        self.backend, self.model, self.api_key, self.base_url, self.timeout = backend, model, api_key.strip(), base_url.rstrip("/"), timeout
        self.name = f"{backend}:{model}"
        # Provider usage only; never retain prompts, credentials or response text.
        self.request_metrics: list[dict[str, Any]] = []

    def _record_response(self, response, started: float, attempt: int) -> dict:
        data = {}
        if response.status_code < 400:
            data = response.json()
        usage = data.get("usageMetadata", {}) if self.backend == "google_ai_studio" else data.get("usage", {})
        self.request_metrics.append({
            "backend": self.name, "attempt": attempt + 1,
            "status_code": response.status_code,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "input_tokens": usage.get("promptTokenCount" if self.backend == "google_ai_studio" else "prompt_tokens"),
            "output_tokens": usage.get("candidatesTokenCount" if self.backend == "google_ai_studio" else "completion_tokens"),
            "total_tokens": usage.get("totalTokenCount" if self.backend == "google_ai_studio" else "total_tokens"),
        })
        return data

    @classmethod
    def from_env(cls) -> "CorrectionLLM | None":
        backend = os.getenv("LLM_BACKEND", "none").strip().lower()
        model = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite").strip()
        if backend == "google_ai_studio" and os.getenv("GOOGLE_AI_STUDIO_API_KEY", "").strip():
            return cls(backend, model, os.environ["GOOGLE_AI_STUDIO_API_KEY"])
        if backend == "openai_compatible" and os.getenv("LLM_API_URL", "").strip():
            return cls(backend, model, os.getenv("LLM_API_KEY", ""), os.environ["LLM_API_URL"])
        return None

    def _complete(self, prompt: str) -> str:
        with httpx.Client(timeout=self.timeout) as client:
            for attempt in range(3):
                started = time.perf_counter()
                recorded = False
                try:
                    if self.backend == "google_ai_studio":
                        cfg: dict[str, Any] = {"temperature": 0.0, "maxOutputTokens": 4096}
                        if not self.model.lower().startswith("gemma"):
                            cfg["responseMimeType"] = "application/json"
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
                        resp = client.post(url, headers={"x-goog-api-key": self.api_key}, json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg})
                        data = self._record_response(resp, started, attempt)
                        recorded = True
                        resp.raise_for_status()
                        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                        return "".join(p.get("text", "") for p in parts if not p.get("thought"))
                    endpoint = self.base_url if self.base_url.endswith("/chat/completions") else f"{self.base_url}/chat/completions"
                    headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
                    body = {"model": self.model, "temperature": 0.0, "max_tokens": 2048, "messages": [{"role": "user", "content": prompt}]}
                    resp = client.post(endpoint, json=body, headers=headers)
                    data = self._record_response(resp, started, attempt)
                    recorded = True
                    resp.raise_for_status()
                    return data["choices"][0]["message"]["content"]
                except httpx.HTTPStatusError as exc:
                    if attempt == 2:
                        raise RuntimeError(f"LLM backend {self.name} HTTP {exc.response.status_code}") from None
                    time.sleep(1.5 * (attempt + 1))
                except Exception as exc:
                    if not recorded:
                        self.request_metrics.append({
                            "backend": self.name, "attempt": attempt + 1,
                            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                            "error_type": type(exc).__name__, "status_code": None,
                            "input_tokens": None, "output_tokens": None, "total_tokens": None,
                        })
                    if attempt == 2:
                        raise
                    time.sleep(1.5 * (attempt + 1))
        return ""

    def advise(self, *, rule_id: str, table: str, description: str, samples: list[dict[str, Any]],
               draft: dict[str, Any] | None, columns: list[str]) -> LLMAdvice:
        want_ops = draft is None
        task = (
            "Đề xuất sửa từng bản ghi ở trường `ops`: [{\"record_id\":int,\"column\":str,\"new\":str|null}]. "
            f"Chỉ được dùng các cột: {columns}. Nếu không đủ căn cứ để biết giá trị đúng, để ops rỗng và nói rõ vì sao. Không bịa giá trị lâm sàng."
            if want_ops else
            "Một bộ luật tất định đã tạo đề xuất sửa bên dưới. Chỉ viết lại phần giải thích ngắn gọn, dễ hiểu cho bác sĩ/Data Steward; KHÔNG đổi hành động sửa."
        )
        prompt = (
            "Bạn là agent sửa lỗi chất lượng dữ liệu OMOP CDM 5.4. Bạn KHÔNG phát hiện lỗi, chỉ giải thích và đề xuất sửa. "
            "Mọi đề xuất sẽ được con người duyệt trước khi áp dụng.\n"
            f"Luật: {rule_id} · bảng cdm.{table} · {description}\n"
            f"Bằng chứng mẫu (tối đa {MAX_SAMPLES}): {json.dumps(samples, ensure_ascii=False, default=str)}\n"
            f"Đề xuất tất định hiện có: {json.dumps(draft, ensure_ascii=False) if draft else 'không có'}\n"
            f"{task}\nTrả về DUY NHẤT một JSON object: "
            '{"explanation": "<=2 câu tiếng Việt, nêu giả định", "confidence": 0..1, "ops": []}'
        )
        parsed = _extract_json_object(self._complete(prompt))
        conf = parsed.get("confidence")
        return LLMAdvice(
            explanation=str(parsed.get("explanation") or "").strip()[:800],
            confidence=max(0.0, min(1.0, float(conf))) if isinstance(conf, (int, float)) else None,
            ops=parsed.get("ops") if want_ops and isinstance(parsed.get("ops"), list) else None,
            backend=self.name,
        )


def validate_llm_ops(raw: list[dict[str, Any]], table: str, allowed_ids: set[int], current: dict[int, dict[str, str | None]]) -> list[FixOp]:
    """Turn raw LLM ops into safe FixOps; silently drop anything that is not strictly valid."""
    ops: list[FixOp] = []
    for item in raw[:MAX_LLM_OPS]:
        try:
            rid, col = int(item["record_id"]), str(item["column"])
            if rid not in allowed_ids or col not in SCHEMA_SPEC[table]["columns"]:
                continue
            new = None if item.get("new") is None else str(item["new"])
            nullable = SCHEMA_SPEC[table]["columns"][col][2]
            if new is None and not nullable:
                continue
            old = current.get(rid, {}).get(col)
            if old == new:
                continue
            op = FixOp("update", table, rid, col, old, new)
            op.validate()
            ops.append(op)
        except (KeyError, TypeError, ValueError):
            continue
    return ops


def pk_column(table: str) -> str:
    return PK[table]
