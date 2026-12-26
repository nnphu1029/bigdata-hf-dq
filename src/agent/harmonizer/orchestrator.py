"""Hybrid Harmonization Orchestrator coordinating System-1, Constraint Solver, and System-2 LLM."""
from __future__ import annotations

import os
import time
from typing import Literal

from .backends.base import DecisionBackend, LLMBackend
from .backends.decision_http import JevDecisionBackend, KaggleDecisionHTTPBackend
from .backends.heuristic import HeuristicDecisionBackend, build_default_questions
from .backends.llm_backends import GoogleAIStudioLLMBackend, OpenAICompatibleLLMBackend
from .catalog import MEASUREMENT_SLOT_META, SLOT_BY_NAME, normalize_ascii_unit
from .models import ColumnMapping, HarmonizationMetrics, MappingSpec, TableProfile
from .solver import solve_table_assignment


class HarmonizationOrchestrator:
    def __init__(
        self,
        *,
        decision_backend: DecisionBackend | None = None,
        llm_backend: LLMBackend | None = None,
        conf_threshold: float = 0.80,
        margin_threshold: float = 0.20,
    ):
        self.decision_backend = decision_backend or HeuristicDecisionBackend()
        self.llm_backend = llm_backend
        self.conf_threshold = conf_threshold
        self.margin_threshold = margin_threshold

    def propose_mapping(
        self,
        profile: TableProfile,
        *,
        mode: Literal["heuristic", "decision_only", "llm_only", "hybrid"] = "hybrid",
        source_table: str = "bronze.raw_source",
    ) -> MappingSpec:
        t0 = time.perf_counter()
        if mode == "llm_only":
            if self.llm_backend is None:
                raise ValueError("Chế độ llm_only yêu cầu cấu hình System-2 LLM backend.")
            col_names = [c.name for c in profile.columns]
            llm_res = self.llm_backend.map_columns(profile, col_names, draft_mappings=None)
            mappings = self._build_mappings_from_llm(profile, llm_res.decisions)
            mappings = _resolve_unique_collisions(mappings)
            total_ms = round((time.perf_counter() - t0) * 1000, 2)
            return MappingSpec(
                source_table=source_table,
                source_name=profile.source_name,
                mappings=mappings,
                metrics=HarmonizationMetrics(
                    mode=mode,
                    system1_backend="none",
                    system2_backend=llm_res.backend_name,
                    total_columns=len(mappings),
                    system1_resolved=0,
                    escalated_to_llm=len(mappings),
                    escalation_rate=1.0 if mappings else 0.0,
                    latency_ms=total_ms,
                    system2_latency_ms=llm_res.latency_ms,
                    input_tokens=llm_res.input_tokens,
                    output_tokens=llm_res.output_tokens,
                ),
            )

        backend = HeuristicDecisionBackend() if mode == "heuristic" else self.decision_backend
        questions = build_default_questions(profile)
        dec_res = backend.score_table(profile, questions)
        decided_label = "heuristic" if backend.name == "heuristic" else "system1"
        mappings = solve_table_assignment(
            profile,
            dec_res.slot_probs,
            unit_probs=dec_res.unit_probs,
            date_probs=dec_res.date_probs,
            gender_probs=dec_res.gender_probs,
            conf_threshold=self.conf_threshold,
            margin_threshold=self.margin_threshold,
            decided_by=decided_label,
        )

        escalated_cols = [m.source_column for m in mappings if m.needs_review]
        sys2_name = "none"
        sys2_ms = 0.0
        in_tok = dec_res.input_tokens
        out_tok = 0
        used_llm_cols = 0

        if mode == "hybrid" and escalated_cols and self.llm_backend is not None:
            llm_res = self.llm_backend.map_columns(profile, escalated_cols, draft_mappings=mappings)
            sys2_name = llm_res.backend_name
            sys2_ms = llm_res.latency_ms
            in_tok += llm_res.input_tokens
            out_tok += llm_res.output_tokens
            used_llm_cols = len(escalated_cols)
            mappings = _merge_llm_refinements(
                mappings,
                llm_res.decisions,
                conf_threshold=self.conf_threshold,
            )
            mappings = _resolve_unique_collisions(mappings)

        total_ms = round((time.perf_counter() - t0) * 1000, 2)
        sys1_resolved = len(mappings) - used_llm_cols
        return MappingSpec(
            source_table=source_table,
            source_name=profile.source_name,
            mappings=mappings,
            metrics=HarmonizationMetrics(
                mode=mode,
                system1_backend=dec_res.backend_name,
                system2_backend=sys2_name,
                total_columns=len(mappings),
                system1_resolved=sys1_resolved,
                escalated_to_llm=used_llm_cols,
                escalation_rate=round(used_llm_cols / max(1, len(mappings)), 4),
                latency_ms=total_ms,
                system1_latency_ms=dec_res.latency_ms,
                system2_latency_ms=sys2_ms,
                input_tokens=in_tok,
                output_tokens=out_tok,
            ),
        )

    def _build_mappings_from_llm(self, profile: TableProfile, decisions: dict[str, dict]) -> list[ColumnMapping]:
        out: list[ColumnMapping] = []
        for col in profile.columns:
            d = decisions.get(col.name, {})
            slot = d.get("semantic_slot", "unmapped_ignore")
            spec = SLOT_BY_NAME.get(slot, SLOT_BY_NAME["unmapped_ignore"])
            unit = normalize_ascii_unit(d.get("unit"))
            if spec.is_measurement:
                meta = MEASUREMENT_SLOT_META[spec.slot]
                if unit not in meta["allowed_units"]:
                    unit = meta["default_unit"]
            else:
                unit = None
            dfmt = d.get("date_format") if spec.is_date else None
            if spec.is_date and not dfmt:
                dfmt = "DD/MM/YYYY" if col.regex_rates.get("date_slash", 0.0) >= 0.5 else "YYYY-MM-DD"
            gmap = d.get("gender_map") if spec.slot == "gender" else None
            if spec.slot == "gender" and not gmap:
                gmap = "AUTO"
            conf = float(d.get("confidence", 0.85 if d else 0.0))
            out.append(
                ColumnMapping(
                    source_column=col.name,
                    semantic_slot=spec.slot,
                    target_table=spec.target_table,
                    unit=unit,
                    date_format=dfmt,
                    gender_map=gmap,
                    confidence=round(conf, 4),
                    margin=0.0,
                    decided_by="system2",
                    needs_review=conf < self.conf_threshold or not d,
                    explanation=d.get("explanation") or spec.description_vi,
                )
            )
        return out


def _merge_llm_refinements(
    mappings: list[ColumnMapping],
    decisions: dict[str, dict],
    *,
    conf_threshold: float = 0.80,
) -> list[ColumnMapping]:
    updated: list[ColumnMapping] = []
    for m in mappings:
        if m.source_column not in decisions:
            updated.append(m)
            continue
        d = decisions[m.source_column]
        slot = d["semantic_slot"]
        spec = SLOT_BY_NAME.get(slot, SLOT_BY_NAME["unmapped_ignore"])
        unit = normalize_ascii_unit(d.get("unit"))
        if spec.is_measurement:
            meta = MEASUREMENT_SLOT_META[spec.slot]
            if unit not in meta["allowed_units"]:
                unit = m.unit or meta["default_unit"]
        else:
            unit = None
        dfmt = d.get("date_format") if spec.is_date else None
        if spec.is_date and not dfmt:
            dfmt = m.date_format or "YYYY-MM-DD"
        gmap = d.get("gender_map") if spec.slot == "gender" else None
        if spec.slot == "gender" and not gmap:
            gmap = m.gender_map or "AUTO"
        conf = float(d.get("confidence", 0.0))
        updated.append(
            m.model_copy(
                update={
                    "semantic_slot": spec.slot,
                    "target_table": spec.target_table,
                    "unit": unit,
                    "date_format": dfmt,
                    "gender_map": gmap,
                    "confidence": round(conf, 4),
                    "decided_by": "system2",
                    "needs_review": (
                        conf < conf_threshold
                        or slot not in SLOT_BY_NAME
                        or spec.slot == "unmapped_ignore"
                    ),
                    "conflict": False,
                    "explanation": d.get("explanation") or m.explanation,
                }
            )
        )
    return updated


def _resolve_unique_collisions(mappings: list[ColumnMapping]) -> list[ColumnMapping]:
    """Ensure no two columns claim the same unique_per_table semantic slot after LLM merge."""
    best_by_slot: dict[str, int] = {}
    out = [m.model_copy() for m in mappings]
    for idx, m in enumerate(out):
        spec = SLOT_BY_NAME[m.semantic_slot]
        if not spec.unique_per_table:
            continue
        if m.semantic_slot not in best_by_slot:
            best_by_slot[m.semantic_slot] = idx
            continue
        prev_idx = best_by_slot[m.semantic_slot]
        prev = out[prev_idx]
        # Prefer system1/locked high confidence over conflicting duplicate; mark loser for review.
        prev_score = (1 if prev.decided_by != "system2" else 0, prev.confidence)
        curr_score = (1 if m.decided_by != "system2" else 0, m.confidence)
        if curr_score > prev_score:
            best_by_slot[m.semantic_slot] = idx
            out[prev_idx].semantic_slot = "unmapped_ignore"
            out[prev_idx].target_table = "UNMAPPED"
            out[prev_idx].unit = None
            out[prev_idx].date_format = None
            out[prev_idx].gender_map = None
            out[prev_idx].conflict = True
            out[prev_idx].needs_review = True
        else:
            out[idx].semantic_slot = "unmapped_ignore"
            out[idx].target_table = "UNMAPPED"
            out[idx].unit = None
            out[idx].date_format = None
            out[idx].gender_map = None
            out[idx].conflict = True
            out[idx].needs_review = True
    return out


def create_orchestrator_from_env(
    *,
    decision_backend_name: str | None = None,
    decision_api_url: str | None = None,
    decision_api_key: str | None = None,
    decision_model: str | None = None,
    llm_backend_name: str | None = None,
    llm_api_url: str | None = None,
    llm_api_key: str | None = None,
    llm_model: str | None = None,
    conf_threshold: float | None = None,
    margin_threshold: float | None = None,
) -> HarmonizationOrchestrator:
    """Construct an orchestrator using environment variables with optional runtime overrides."""
    dec_name = (decision_backend_name or os.getenv("DECISION_BACKEND", "heuristic")).strip().lower()
    dec_url = (decision_api_url if decision_api_url is not None else os.getenv("DECISION_API_URL", "")).strip()
    dec_key = decision_api_key.strip() if decision_api_key and decision_api_key.strip() else os.getenv("DECISION_API_KEY", "").strip()
    dec_mod = (decision_model if decision_model is not None else os.getenv("DECISION_MODEL", "")).strip()

    if dec_name == "kaggle_http" and dec_url:
        dec_backend: DecisionBackend = KaggleDecisionHTTPBackend(
            dec_url, model=dec_mod or "LiquidAI/d1-2B", api_key=dec_key
        )
    elif dec_name in ("jev_api", "liquid_api") and dec_url and dec_key:
        dec_backend = JevDecisionBackend(dec_url, dec_key, model=dec_mod or "d1.2")
    else:
        dec_backend = HeuristicDecisionBackend()

    l_name = (llm_backend_name or os.getenv("LLM_BACKEND", "google_ai_studio")).strip().lower()
    l_url = (llm_api_url if llm_api_url is not None else os.getenv("LLM_API_URL", "")).strip()
    l_mod = (llm_model if llm_model is not None else os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")).strip()
    override_llm_key = llm_api_key.strip() if llm_api_key and llm_api_key.strip() else ""
    google_key = override_llm_key if (override_llm_key and l_name == "google_ai_studio") else os.getenv("GOOGLE_AI_STUDIO_API_KEY", "").strip()
    llm_key = override_llm_key if (override_llm_key and l_name == "openai_compatible") else os.getenv("LLM_API_KEY", "").strip()

    llm_backend: LLMBackend | None = None
    if l_name == "google_ai_studio" and google_key:
        llm_backend = GoogleAIStudioLLMBackend(google_key, model=l_mod or "gemini-3.5-flash-lite")
    elif l_name == "openai_compatible" and l_url:
        llm_backend = OpenAICompatibleLLMBackend(l_url, llm_key, model=l_mod or "Gemma-4-31B-it")

    conf = conf_threshold if conf_threshold is not None else float(os.getenv("HARMONIZER_CONF_THRESHOLD", "0.80"))
    margin = margin_threshold if margin_threshold is not None else float(os.getenv("HARMONIZER_MARGIN_THRESHOLD", "0.20"))
    return HarmonizationOrchestrator(
        decision_backend=dec_backend,
        llm_backend=llm_backend,
        conf_threshold=conf,
        margin_threshold=margin,
    )
