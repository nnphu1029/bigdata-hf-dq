"""Typed runtime settings; production windows and model thresholds are external."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
import math


@dataclass(frozen=True)
class DQSettings:
    reference_start: date
    reference_end: date
    current_start: date
    current_end: date
    iqr_multiplier: float
    psi_warning_threshold: float
    psi_high_threshold: float
    min_reference_group: int
    min_current_group: int
    if_contamination: float
    if_min_reference_rows: int
    minimum_birth_year: int

    @classmethod
    def from_env(cls) -> "DQSettings":
        """Load and validate comparison windows and detector parameters."""
        settings = cls(
            reference_start=date.fromisoformat(os.getenv("DQ_REFERENCE_START", "2024-01-01")),
            reference_end=date.fromisoformat(os.getenv("DQ_REFERENCE_END", "2025-12-31")),
            current_start=date.fromisoformat(os.getenv("DQ_CURRENT_START", "2026-01-01")),
            current_end=date.fromisoformat(os.getenv("DQ_CURRENT_END", "2026-12-31")),
            iqr_multiplier=float(os.getenv("DQ_IQR_MULTIPLIER", "1.5")),
            psi_warning_threshold=float(os.getenv("DQ_PSI_WARNING_THRESHOLD", "0.10")),
            psi_high_threshold=float(os.getenv("DQ_PSI_HIGH_THRESHOLD", "0.25")),
            min_reference_group=int(os.getenv("DQ_MIN_REFERENCE_GROUP", "20")),
            min_current_group=int(os.getenv("DQ_MIN_CURRENT_GROUP", "10")),
            if_contamination=float(os.getenv("DQ_IF_CONTAMINATION", "0.05")),
            if_min_reference_rows=int(os.getenv("DQ_IF_MIN_REFERENCE_ROWS", "30")),
            minimum_birth_year=int(os.getenv("DQ_MINIMUM_BIRTH_YEAR", "1850")),
        )
        numeric_settings = {
            "DQ_IQR_MULTIPLIER": settings.iqr_multiplier,
            "DQ_PSI_WARNING_THRESHOLD": settings.psi_warning_threshold,
            "DQ_PSI_HIGH_THRESHOLD": settings.psi_high_threshold,
            "DQ_IF_CONTAMINATION": settings.if_contamination,
        }
        non_finite = [name for name, value in numeric_settings.items() if not math.isfinite(value)]
        if non_finite:
            raise ValueError(f"These settings must be finite numbers: {non_finite}")
        if not (1 <= settings.minimum_birth_year <= 9999):
            raise ValueError("DQ_MINIMUM_BIRTH_YEAR must be between 1 and 9999")
        if settings.reference_start > settings.reference_end:
            raise ValueError("DQ_REFERENCE_START must be on or before DQ_REFERENCE_END")
        if settings.current_start > settings.current_end:
            raise ValueError("DQ_CURRENT_START must be on or before DQ_CURRENT_END")
        if settings.reference_end >= settings.current_start:
            raise ValueError("Reference and current windows must not overlap")
        if settings.iqr_multiplier <= 0:
            raise ValueError("DQ_IQR_MULTIPLIER must be positive")
        if settings.min_reference_group < 1 or settings.min_current_group < 1:
            raise ValueError("DQ_MIN_REFERENCE_GROUP and DQ_MIN_CURRENT_GROUP must be >= 1")
        if settings.if_min_reference_rows < 2:
            raise ValueError("DQ_IF_MIN_REFERENCE_ROWS must be >= 2")
        if not (0 < settings.psi_warning_threshold < settings.psi_high_threshold):
            raise ValueError("PSI thresholds must satisfy 0 < warning < high")
        if not (0 < settings.if_contamination <= 0.5):
            raise ValueError("DQ_IF_CONTAMINATION must be in (0, 0.5]")
        return settings
