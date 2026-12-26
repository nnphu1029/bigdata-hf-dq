"""Pydantic data contracts for profiling, System-1 decisions, and MappingSpec."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ColumnProfile(BaseModel):
    name: str
    inferred_dtype: Literal["numeric", "integer", "date", "categorical", "text", "empty"]
    row_count: int
    non_null_count: int
    null_rate: float
    unique_count: int
    unique_ratio: float
    int_ratio: float = 0.0
    numeric_stats: dict[str, float] | None = None
    regex_rates: dict[str, float] = Field(default_factory=dict)
    top_values: list[str] = Field(default_factory=list)
    sample_values: list[str] = Field(default_factory=list)

    # Full-dataset statistics from Bronze Inspection.
    full_non_null_count: int | None = None
    full_null_rate: float | None = None


    # Full-dataset statistics from Bronze Inspection.
    full_non_null_count: int | None = None
    full_null_rate: float | None = None



class TableProfile(BaseModel):
    source_name: str
    row_count: int
    sample_size: int
    columns: list[ColumnProfile]
    pairwise_hints: dict[str, Any] = Field(default_factory=dict)

    # Profiling provenance.
    profile_version: int = 2
    statistics_scope: Literal["sample"] = "sample"
    sampling_strategy: str = "unspecified"
    dataset_id: str | None = None
    source_format: str | None = None
    manifest_sha256: str | None = None


    # Profiling provenance.
    profile_version: int = 2
    statistics_scope: Literal["sample"] = "sample"
    sampling_strategy: str = "unspecified"
    dataset_id: str | None = None
    source_format: str | None = None
    manifest_sha256: str | None = None


    def to_compact_state_text(self) -> str:
        """Render a compact JSON-like summary suitable for System-1/System-2 prompts."""
        import json

        compact_cols = []
        for col in self.columns:
            item: dict[str, Any] = {
                "col": col.name,
                "dtype": col.inferred_dtype,
                "null": round(col.null_rate, 3),
                "uniq": round(col.unique_ratio, 3),
            }
            if col.numeric_stats:
                item["stats"] = {
                    k: round(v, 2)
                    for k, v in col.numeric_stats.items()
                    if k in {"min", "p05", "median", "p95", "max"}
                }
            active_regex = {k: round(v, 2) for k, v in col.regex_rates.items() if v >= 0.05}
            if active_regex:
                item["regex"] = active_regex
            if col.top_values:
                item["top"] = col.top_values[:6]
            elif col.sample_values:
                item["samples"] = col.sample_values[:5]
            compact_cols.append(item)

        payload = {
            "domain": "Vietnam Heart Failure Registry -> OMOP CDM 5.4 (person, condition_occurrence, measurement, drug_exposure)",
            "source_name": self.source_name,
            "rows": self.row_count,
            "sample_rows": self.sample_size,
            "pairwise_hints": self.pairwise_hints,
            "columns": compact_cols,
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class DecisionQuestion(BaseModel):
    name: str
    qtype: Literal["choice", "noul"] = "choice"
    instructions: str
    options: list[str]
    criteria: dict[str, str] | None = None


class CandidateScore(BaseModel):
    slot: str
    prob: float


class ColumnMapping(BaseModel):
    source_column: str
    semantic_slot: str
    target_table: str
    unit: str | None = None
    date_format: str | None = None
    gender_map: str | None = None
    confidence: float
    margin: float
    decided_by: Literal["system1", "system2", "heuristic", "human"]
    needs_review: bool = False
    conflict: bool = False
    top_candidates: list[CandidateScore] = Field(default_factory=list)
    explanation: str = ""


class HarmonizationMetrics(BaseModel):
    mode: str
    system1_backend: str
    system2_backend: str
    total_columns: int
    system1_resolved: int
    escalated_to_llm: int
    escalation_rate: float
    latency_ms: float
    system1_latency_ms: float = 0.0
    system2_latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0


class MappingSpec(BaseModel):
    source_table: str = "bronze.raw_source"
    source_name: str
    mappings: list[ColumnMapping]
    metrics: HarmonizationMetrics
