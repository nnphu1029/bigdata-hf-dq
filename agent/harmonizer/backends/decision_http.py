"""HTTP System-1 decision backends for Kaggle-hosted models and Jev/Liquid APIs."""
from __future__ import annotations

import time
from typing import Any

import httpx

from ..catalog import ALL_ALLOWED_UNITS, ALL_SLOT_NAMES, DATE_FORMAT_CHOICES
from ..models import DecisionQuestion, TableProfile
from .base import DecisionResult
from .heuristic import HeuristicDecisionBackend


def _normalize_dist(raw: dict[str, float] | None, allowed: list[str]) -> dict[str, float]:
    if not raw:
        return {}
    cleaned = {k: max(0.0, float(v)) for k, v in raw.items() if k in allowed}
    total = sum(cleaned.values())
    if total <= 0:
        return {}
    return {k: v / total for k, v in cleaned.items()}


class KaggleDecisionHTTPBackend:
    """Calls self-hosted LiquidAI/d1-2B or baselabs/elephant-1 on Kaggle 2x T4 via tunnel."""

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

        state = profile.to_compact_state_text()
        payload = {
            "model": self.model,
            "state": state,
            "questions": {
                qname: {
                    "type": q.qtype,
                    "instructions": q.instructions,
                    "options": q.options,
                    "criteria": q.criteria or {opt: opt for opt in q.options},
                }
                for qname, q in questions.items()
            },
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        t0 = time.perf_counter()
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/v1/decide", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)

        raw_results: dict[str, Any] = data.get("results", data)
        # Seed defaults with heuristic for non-queried auxiliary distributions.
        base = self._fallback.score_table(profile, questions)
        slot_probs = dict(base.slot_probs)
        unit_probs = dict(base.unit_probs)
        date_probs = dict(base.date_probs)
        gender_probs = dict(base.gender_probs)

        for col in profile.columns:
            s_res = raw_results.get(f"slot::{col.name}", {})
            probs = _normalize_dist(s_res.get("probabilities"), list(ALL_SLOT_NAMES))
            if probs:
                slot_probs[col.name] = probs

            u_res = raw_results.get(f"unit::{col.name}", {})
            u_probs = _normalize_dist(u_res.get("probabilities"), list(ALL_ALLOWED_UNITS))
            if u_probs:
                unit_probs[col.name] = u_probs

            d_res = raw_results.get(f"date::{col.name}", {})
            d_probs = _normalize_dist(d_res.get("probabilities"), list(DATE_FORMAT_CHOICES))
            if d_probs:
                date_probs[col.name] = d_probs

            g_res = raw_results.get(f"gender::{col.name}", {})
            g_probs = _normalize_dist(g_res.get("probabilities"), ["M_F", "NAM_NU", "NUM_1_2", "NUM_0_1"])
            if g_probs:
                gender_probs[col.name] = g_probs

        return DecisionResult(
            slot_probs=slot_probs,
            unit_probs=unit_probs,
            date_probs=date_probs,
            gender_probs=gender_probs,
            latency_ms=latency_ms,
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
        self.api_url = url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.name = f"liquid_api:{model}" if "liquid.ai" in url else f"jev_api:{model}"
        self._fallback = HeuristicDecisionBackend()

    def score_table(self, profile: TableProfile, questions: dict[str, DecisionQuestion]) -> DecisionResult:
        if not self.api_url or not self.api_key:
            raise ValueError("DECISION_API_URL và DECISION_API_KEY cần thiết cho liquid_api / jev_api.")

        state = profile.to_compact_state_text()
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        q_items = list(questions.items())
        chunk_size = 120  # Liquid System-One API allows up to 128 questions per call.
        raw_results: dict[str, Any] = {}
        total_input_tokens = 0
        t0 = time.perf_counter()

        with httpx.Client(timeout=self.timeout) as client:
            for idx in range(0, max(1, len(q_items)), chunk_size):
                batch = q_items[idx : idx + chunk_size]
                payload = {
                    "model": self.model,
                    "state": state,
                    "questions": {
                        qname: {
                            "type": q.qtype,
                            "instructions": q.instructions,
                            "criteria": q.criteria or {opt: opt for opt in q.options},
                        }
                        for qname, q in batch
                    },
                }
                resp = client.post(self.api_url, json=payload, headers=headers)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Liquid/Jev API HTTP {resp.status_code}: {resp.text[:500]}")
                data = resp.json()
                chunk_answers = data.get("answers") or data.get("results") or {}
                if isinstance(chunk_answers, dict):
                    raw_results.update(chunk_answers)
                total_input_tokens += int(data.get("usage", {}).get("input_tokens", 0))

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        base = self._fallback.score_table(profile, questions)
        slot_probs = dict(base.slot_probs)
        unit_probs = dict(base.unit_probs)
        date_probs = dict(base.date_probs)
        gender_probs = dict(base.gender_probs)

        for col in profile.columns:
            if f"slot::{col.name}" in raw_results:
                probs = _normalize_dist(raw_results[f"slot::{col.name}"].get("probabilities"), list(ALL_SLOT_NAMES))
                if probs:
                    slot_probs[col.name] = probs
            if f"unit::{col.name}" in raw_results:
                u_probs = _normalize_dist(raw_results[f"unit::{col.name}"].get("probabilities"), list(ALL_ALLOWED_UNITS))
                if u_probs:
                    unit_probs[col.name] = u_probs
            if f"date::{col.name}" in raw_results:
                d_probs = _normalize_dist(raw_results[f"date::{col.name}"].get("probabilities"), list(DATE_FORMAT_CHOICES))
                if d_probs:
                    date_probs[col.name] = d_probs
            if f"gender::{col.name}" in raw_results:
                g_probs = _normalize_dist(raw_results[f"gender::{col.name}"].get("probabilities"), ["M_F", "NAM_NU", "NUM_1_2", "NUM_0_1"])
                if g_probs:
                    gender_probs[col.name] = g_probs

        return DecisionResult(
            slot_probs=slot_probs,
            unit_probs=unit_probs,
            date_probs=date_probs,
            gender_probs=gender_probs,
            latency_ms=latency_ms,
            input_tokens=total_input_tokens or (len(state) // 4),
            backend_name=self.name,
        )
