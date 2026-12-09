"""Abstract interfaces and result types for System-1 decision and System-2 LLM backends."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..models import ColumnMapping, DecisionQuestion, TableProfile


@dataclass
class DecisionResult:
    slot_probs: dict[str, dict[str, float]]
    unit_probs: dict[str, dict[str, float]] = field(default_factory=dict)
    date_probs: dict[str, dict[str, float]] = field(default_factory=dict)
    gender_probs: dict[str, dict[str, float]] = field(default_factory=dict)
    latency_ms: float = 0.0
    input_tokens: int = 0
    backend_name: str = "heuristic"


@dataclass
class LLMRefineResult:
    decisions: dict[str, dict]
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    backend_name: str = "none"


class DecisionBackend(Protocol):
    name: str

    def score_table(self, profile: TableProfile, questions: dict[str, DecisionQuestion]) -> DecisionResult:
        """Score every column across OMOP semantic slots and transform choices."""


class LLMBackend(Protocol):
    name: str

    def map_columns(
        self,
        profile: TableProfile,
        target_columns: list[str],
        draft_mappings: list[ColumnMapping] | None = None,
    ) -> LLMRefineResult:
        """Refine ambiguous columns or map all columns in structured JSON."""
