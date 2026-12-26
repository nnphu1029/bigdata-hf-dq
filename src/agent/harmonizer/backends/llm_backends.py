"""System-2 LLM adapters for Google AI Studio and OpenAI-compatible APIs (FPT, Groq, OpenRouter, vLLM)."""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from ..privacy import build_remote_state

from ..catalog import ALL_ALLOWED_UNITS, ALL_SLOT_NAMES, SEMANTIC_SLOTS, normalize_ascii_unit
from ..models import ColumnMapping, TableProfile
from .base import LLMRefineResult

_SLOT_CATALOG_TEXT = "\n".join(
    f"- {s.slot} ({s.target_table}): {s.description_en}" for s in SEMANTIC_SLOTS
)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Salvage individually valid mapping objects if truncated or marred by stray text.
        decoder = json.JSONDecoder()
        recovered: list[dict[str, Any]] = []
        idx = 0
        while idx < len(text):
            pos = text.find("{", idx)
            if pos == -1:
                break
            try:
                obj, next_idx = decoder.raw_decode(text, pos)
                if isinstance(obj, dict) and "source_column" in obj:
                    recovered.append(obj)
                idx = next_idx
            except json.JSONDecodeError:
                idx = pos + 1
        return {"mappings": recovered}


_GEMINI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "mappings": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "source_column": {"type": "STRING"},
                    "semantic_slot": {"type": "STRING", "enum": list(ALL_SLOT_NAMES)},
                    "unit": {"type": "STRING", "nullable": True},
                    "date_format": {"type": "STRING", "nullable": True},
                    "gender_map": {"type": "STRING", "nullable": True},
                    "confidence": {"type": "NUMBER"},
                    "explanation_vi": {"type": "STRING"},
                },
                "required": ["source_column", "semantic_slot", "confidence", "explanation_vi"],
            },
        }
    },
    "required": ["mappings"],
}


def _build_llm_prompt(
    profile: TableProfile,
    target_columns: list[str],
    draft_mappings: list[ColumnMapping] | None = None,
) -> str:
    locked_summary = []
    draft_summary = []
    if draft_mappings:
        for m in draft_mappings:
            if m.source_column in target_columns:
                cands = ", ".join(f"{c.slot}:{c.prob:.2f}" for c in m.top_candidates[:3])
                draft_summary.append(
                    f"- {m.source_column}: draft={m.semantic_slot} (conf={m.confidence:.2f}, candidates=[{cands}])"
                )
            elif m.semantic_slot != "unmapped_ignore":
                locked_summary.append(f"{m.source_column}->{m.semantic_slot}")

    return (
        "You are an OMOP CDM 5.4 healthcare data harmonization expert for the Vietnam Heart Failure Registry.\n"
        "Task: Map each requested source column to the SINGLE best OMOP semantic_slot and infer its unit/date_format/gender_map.\n\n"
        f"Available semantic_slot values:\n{_SLOT_CATALOG_TEXT}\n\n"
        f"Allowed units for measurement slots: {', '.join(ALL_ALLOWED_UNITS)} (use null for non-measurement slots).\n"
        "Allowed date_format: YYYY-MM-DD | DD/MM/YYYY | MM/DD/YYYY | null.\n"
        "Allowed gender_map: M_F | NAM_NU | NUM_1_2 | NUM_0_1 | null.\n\n"
        f"Table Profile JSON:\n{build_remote_state(profile)}\n\n"
        + (f"Already locked unique slots (avoid reusing unless clearly wrong): {', '.join(locked_summary)}\n\n" if locked_summary else "")
        + (f"System-1 draft candidates for ambiguous columns:\n" + "\n".join(draft_summary) + "\n\n" if draft_summary else "")
        + f"Target columns to map: {json.dumps(target_columns, ensure_ascii=False)}\n\n"
        "Important rules:\n"
        "1. Use pairwise_hints: bp_pairs identifies higher=meas_systolic_bp and lower=meas_diastolic_bp; range_pairs identifies low=meas_lvef_range_low and high=meas_lvef_range_high; date_pairs identifies ordered drug_start_date -> drug_end_date.\n"
        "2. When column names are abbreviated (Vietnamese or English) or anonymized (e.g. c01..c23), infer from clinical distributions, null rates, unique ratios, and regex patterns: LVEF % (~10-80), BNP (~30-3000), NT-proBNP (right-skewed, hundreds to tens of thousands), Creatinine (umol/L ~40-500 or mg/dL ~0.4-6), Potassium (~2.8-6.5), Heart rate (~45-150), SBP > DBP, optional override columns (mostly NULL with rare negative ints or unmapped units).\n"
        "3. Keep explanation_vi concise (<= 15 words).\n"
        "4. Return ONLY valid JSON with key 'mappings' as an array of objects: "
        '{"source_column": str, "semantic_slot": str, "unit": str|null, "date_format": str|null, "gender_map": str|null, "confidence": float, "explanation_vi": str}.'
    )


def _normalize_decisions(payload: dict[str, Any], target_columns: list[str]) -> dict[str, dict]:
    items = payload.get("mappings", [])
    out: dict[str, dict] = {}
    valid_slots = set(ALL_SLOT_NAMES)
    target_set = set(target_columns)
    for item in items:
        if not isinstance(item, dict):
            continue
        col = str(item.get("source_column", "")).strip()
        if col not in target_set:
            continue
        slot = str(item.get("semantic_slot", "unmapped_ignore")).strip()
        if slot not in valid_slots:
            slot = "unmapped_ignore"
        unit = normalize_ascii_unit(item.get("unit"))
        dfmt = item.get("date_format")
        if dfmt not in ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY"):
            dfmt = None
        gmap = item.get("gender_map")
        if gmap not in ("M_F", "NAM_NU", "NUM_1_2", "NUM_0_1", "AUTO"):
            gmap = None
        conf = item.get("confidence", 0.85)
        try:
            conf_f = max(0.0, min(1.0, float(conf)))
        except (TypeError, ValueError):
            conf_f = 0.85
        out[col] = {
            "semantic_slot": slot,
            "unit": unit,
            "date_format": dfmt,
            "gender_map": gmap,
            "confidence": conf_f,
            "explanation": str(item.get("explanation_vi", "") or item.get("explanation", "")).strip(),
        }
    return out


class GoogleAIStudioLLMBackend:
    """Google AI Studio REST adapter (gemini-3.5-flash-lite, gemma-4-26b-a4b-it, etc.)."""

    def __init__(self, api_key: str, *, model: str = "gemini-3.5-flash-lite", timeout: float = 45.0):
        self.api_key = api_key.strip()
        self.model = model
        self.timeout = timeout
        self.name = f"google_ai_studio:{model}"

    def map_columns(
        self,
        profile: TableProfile,
        target_columns: list[str],
        draft_mappings: list[ColumnMapping] | None = None,
    ) -> LLMRefineResult:
        if not self.api_key:
            raise ValueError("GOOGLE_AI_STUDIO_API_KEY chưa được cấu hình.")
        if not target_columns:
            return LLMRefineResult(decisions={}, backend_name=self.name)

        prompt = _build_llm_prompt(profile, target_columns, draft_mappings)
        is_thinking = any(tok in self.model.lower() for tok in ("gemma-4", "gemini-3.8", "gemini-3.7", "gemini-3.6", "gemini-3-flash"))
        gen_cfg: dict[str, Any] = {
            "temperature": 0.0,
            "maxOutputTokens": 4096,
        }
        if not self.model.lower().startswith("gemma"):
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = _GEMINI_RESPONSE_SCHEMA
        _ = is_thinking

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key}
        body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen_cfg}

        t0 = time.perf_counter()
        last_exc: Exception | None = None
        data: dict[str, Any] = {}
        with httpx.Client(timeout=self.timeout) as client:
            for attempt in range(3):
                try:
                    resp = client.post(url, headers=headers, json=body)
                    if resp.status_code == 429 and attempt < 2:
                        time.sleep(2.0 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    break
                except httpx.HTTPStatusError as exc:
                    last_exc = RuntimeError(f"LLM backend {self.name} HTTP {exc.response.status_code}")
                    if attempt < 2:
                        time.sleep(1.0)
                    else:
                        raise last_exc from None
                except Exception as exc:
                    last_exc = exc
                    if attempt < 2:
                        time.sleep(1.0)
                    else:
                        raise last_exc

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        parsed = _extract_json_object(text)
        decisions = _normalize_decisions(parsed, target_columns)
        usage = data.get("usageMetadata", {})
        return LLMRefineResult(
            decisions=decisions,
            latency_ms=latency_ms,
            input_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=int(usage.get("candidatesTokenCount", 0)),
            backend_name=self.name,
        )


class OpenAICompatibleLLMBackend:
    """OpenAI-compatible REST adapter for FPT Token Factory, Groq, OpenRouter, or vLLM."""

    def __init__(self, base_url: str, api_key: str, *, model: str, timeout: float = 45.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model
        self.timeout = timeout
        self.name = f"openai_compatible:{model}"

    def map_columns(
        self,
        profile: TableProfile,
        target_columns: list[str],
        draft_mappings: list[ColumnMapping] | None = None,
    ) -> LLMRefineResult:
        if not self.base_url:
            raise ValueError("LLM_API_URL chưa được cấu hình cho openai_compatible.")
        if not target_columns:
            return LLMRefineResult(decisions={}, backend_name=self.name)

        prompt = _build_llm_prompt(profile, target_columns, draft_mappings)
        endpoint = self.base_url if self.base_url.endswith("/chat/completions") else f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": 2048,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }

        t0 = time.perf_counter()
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(endpoint, json=payload, headers=headers)
            if resp.status_code == 400 and "response_format" in resp.text:
                payload.pop("response_format", None)
                resp = client.post(endpoint, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        text = data["choices"][0]["message"]["content"]
        parsed = _extract_json_object(text)
        decisions = _normalize_decisions(parsed, target_columns)
        usage = data.get("usage", {})
        return LLMRefineResult(
            decisions=decisions,
            latency_ms=latency_ms,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            backend_name=self.name,
        )
