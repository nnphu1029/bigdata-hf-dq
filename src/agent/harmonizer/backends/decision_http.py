"""HTTP System-1 decision backends for Kaggle-hosted models and Jev/Liquid APIs."""
from __future__ import annotations

import time
from typing import Any

import httpx

from ..privacy import build_remote_state

from ..catalog import ALL_ALLOWED_UNITS, ALL_SLOT_NAMES, DATE_FORMAT_CHOICES
from ..models import DecisionQuestion, TableProfile
from .base import DecisionResult
from .heuristic import HeuristicDecisionBackend

_GENDER_CHOICES = ["M_F", "NAM_NU", "NUM_1_2", "NUM_0_1"]
_DIST_FIELDS = (
    ("slot", "slot_probs", list(ALL_SLOT_NAMES)),
    ("unit", "unit_probs", list(ALL_ALLOWED_UNITS)),
    ("date", "date_probs", list(DATE_FORMAT_CHOICES)),
    ("gender", "gender_probs", _GENDER_CHOICES),
)


def _normalize_dist(raw: dict[str, float] | None, allowed: list[str]) -> dict[str, float]:
    if not raw:
        return {}
    cleaned = {k: max(0.0, float(v)) for k, v in raw.items() if k in allowed}
    total = sum(cleaned.values())
    return {k: v / total for k, v in cleaned.items()} if total > 0 else {}


def _merge_results(
    fallback: HeuristicDecisionBackend,
    profile: TableProfile,
    questions: dict[str, DecisionQuestion],
    raw_results: dict[str, Any],
    *,
    latency_ms: float,
    input_tokens: int,
    backend_name: str,
) -> DecisionResult:
    base = fallback.score_table(profile, questions)
    dists = {attr: dict(getattr(base, attr)) for _, attr, _ in _DIST_FIELDS}
    for col in profile.columns:
        for prefix, attr, allowed in _DIST_FIELDS:
            entry = raw_results.get(f"{prefix}::{col.name}")
            if isinstance(entry, dict):
                probs = _normalize_dist(entry.get("probabilities"), allowed)
                if probs:
                    dists[attr][col.name] = probs
    return DecisionResult(
        slot_probs=dists["slot_probs"],
        unit_probs=dists["unit_probs"],
        date_probs=dists["date_probs"],
        gender_probs=dists["gender_probs"],
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        backend_name=backend_name,
    )


class KaggleDecisionHTTPBackend:
    """Calls self-hosted decision model over HTTP (/v1/decide)."""

    def __init__(self, base_url: str, *, model: str = "LiquidAI/d1-2B", api_key: str = "", timeout: float = 90.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.name = f"kaggle_http:{model}"
        self._fallback = HeuristicDecisionBackend()

    def score_table(self, profile: TableProfile, questions: dict[str, DecisionQuestion]) -> DecisionResult:
        if not self.base_url:
            raise ValueError("DECISION_API_URL chưa được cấu hình cho backend kaggle_http.")
        state = build_remote_state(profile)
        payload = {
            "model": self.model,
            "state": state,
            "questions": {
                k: {"type": q.qtype, "instructions": q.instructions, "options": q.options, "criteria": q.criteria or {o: o for o in q.options}}
                for k, q in questions.items()
            },
        }
        headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})}
        t0 = time.perf_counter()
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/v1/decide", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return _merge_results(
            self._fallback, profile, questions, data.get("results", data),
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            input_tokens=int(data.get("input_tokens", len(state) // 4)),
            backend_name=self.name,
        )


class JevDecisionBackend:
    """Adapter for Liquid AI Decision API (/decisions/v1/systemone) and TypeSafe Jev APIs."""

    def __init__(self, api_url: str, api_key: str, *, model: str = "d1.2", timeout: float = 60.0):
        url = api_url.rstrip("/")
        if url.endswith("/decisions"):
            url = f"{url}/v1/systemone"
        elif url.endswith("/decisions/v1"):
            url = f"{url}/systemone"
        self.api_url, self.api_key, self.model, self.timeout = url, api_key, model, timeout
        self.name = f"liquid_api:{model}" if "liquid.ai" in url else f"jev_api:{model}"
        self._fallback = HeuristicDecisionBackend()

    def score_table(self, profile: TableProfile, questions: dict[str, DecisionQuestion]) -> DecisionResult:
        if not self.api_url or not self.api_key:
            raise ValueError("DECISION_API_URL và DECISION_API_KEY cần thiết cho liquid_api / jev_api.")
        state = build_remote_state(profile)
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"}
        q_items = list(questions.items())
        raw_results: dict[str, Any] = {}
        total_in_tok = 0
        t0 = time.perf_counter()
        with httpx.Client(timeout=self.timeout) as client:
            for idx in range(0, max(1, len(q_items)), 120):
                payload = {
                    "model": self.model,
                    "state": state,
                    "questions": {
                        k: {"type": q.qtype, "instructions": q.instructions, "criteria": q.criteria or {o: o for o in q.options}}
                        for k, q in q_items[idx : idx + 120]
                    },
                }
                resp = client.post(self.api_url, json=payload, headers=headers)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Liquid/Jev API HTTP {resp.status_code}: {resp.text[:500]}")
                data = resp.json()
                chunk = data.get("answers") or data.get("results") or {}
                if isinstance(chunk, dict):
                    raw_results.update(chunk)
                total_in_tok += int(data.get("usage", {}).get("input_tokens", 0))
        return _merge_results(
            self._fallback, profile, questions, raw_results,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            input_tokens=total_in_tok or (len(state) // 4),
            backend_name=self.name,
        )
