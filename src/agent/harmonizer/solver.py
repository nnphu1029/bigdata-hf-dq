"""Global table assignment solver with constraint enforcement and escalation flags."""
from __future__ import annotations

import numpy as np
from scipy.optimize import linear_sum_assignment

from .catalog import (
    ALL_SLOT_NAMES,
    MEASUREMENT_SLOT_META,
    SLOT_BY_NAME,
    UNIQUE_SLOT_NAMES,
    normalize_ascii_unit,
)
from .models import CandidateScore, ColumnMapping, TableProfile


def _best_choice(probs: dict[str, float] | None, allowed: tuple[str, ...] | None = None) -> tuple[str | None, float]:
    if not probs:
        return (allowed[0], 0.0) if allowed else (None, 0.0)
    filtered = {k: float(v) for k, v in probs.items() if allowed is None or k in allowed}
    if not filtered:
        return (allowed[0], 0.0) if allowed else (None, 0.0)
    best_key = max(filtered, key=lambda key: filtered[key])
    return best_key, float(filtered[best_key])


def solve_table_assignment(
    profile: TableProfile,
    slot_probs: dict[str, dict[str, float]],
    *,
    unit_probs: dict[str, dict[str, float]] | None = None,
    date_probs: dict[str, dict[str, float]] | None = None,
    gender_probs: dict[str, dict[str, float]] | None = None,
    conf_threshold: float = 0.80,
    margin_threshold: float = 0.20,
    decided_by: str = "system1",
) -> list[ColumnMapping]:
    """Solve collision-free column-to-OMOP-slot assignment using Hungarian optimization."""
    unit_probs = unit_probs or {}
    date_probs = date_probs or {}
    gender_probs = gender_probs or {}

    col_names = [col.name for col in profile.columns]
    n_cols = len(col_names)
    unique_slots = list(UNIQUE_SLOT_NAMES)
    n_unique = len(unique_slots)

    # Columns 0..n_unique-1 are unique OMOP slots; columns n_unique..n_unique+n_cols-1 are unmapped_ignore copies.
    cost_matrix = np.full((n_cols, n_unique + n_cols), 20.0, dtype=float)
    eps = 1e-6

    for row_idx, col_name in enumerate(col_names):
        probs = slot_probs.get(col_name, {})
        for col_idx, slot_name in enumerate(unique_slots):
            p = max(eps, min(1.0, float(probs.get(slot_name, eps))))
            cost_matrix[row_idx, col_idx] = -np.log(p)
        p_ignore = max(eps, min(1.0, float(probs.get("unmapped_ignore", 0.01))))
        cost_matrix[row_idx, n_unique + row_idx] = -np.log(p_ignore)
        # Disallow stealing another column's dedicated ignore column.
        for other_idx in range(n_cols):
            if other_idx != row_idx:
                cost_matrix[row_idx, n_unique + other_idx] = 1e6

    row_ind, col_ind = linear_sum_assignment(cost_matrix)
    assigned: dict[str, str] = {}
    for r, c in zip(row_ind, col_ind):
        slot_name = unique_slots[c] if c < n_unique else "unmapped_ignore"
        assigned[col_names[r]] = slot_name

    # Apply deterministic pairwise consistency checks & swaps where needed.
    conflicts: set[str] = set()
    _apply_pairwise_checks(profile, assigned, conflicts)

    mappings: list[ColumnMapping] = []
    for col in profile.columns:
        cname = col.name
        slot = assigned[cname]
        spec = SLOT_BY_NAME[slot]
        probs = slot_probs.get(cname, {})

        ranked = sorted(
            ((s, float(probs.get(s, 0.0))) for s in ALL_SLOT_NAMES),
            key=lambda item: item[1],
            reverse=True,
        )
        top_candidates = [CandidateScore(slot=s, prob=round(p, 4)) for s, p in ranked[:3]]
        assigned_prob = float(probs.get(slot, ranked[0][1] if ranked else 0.0))
        second_prob = ranked[1][1] if (len(ranked) > 1 and ranked[0][0] == slot) else (ranked[0][1] if ranked else 0.0)
        margin = max(0.0, assigned_prob - second_prob) if assigned_prob >= second_prob else assigned_prob - second_prob

        unit: str | None = None
        unit_conf = 1.0
        if spec.is_measurement:
            meta = MEASUREMENT_SLOT_META[slot]
            allowed = tuple(meta["allowed_units"])
            best_unit, unit_conf = _best_choice(unit_probs.get(cname), allowed=allowed)
            unit = normalize_ascii_unit(best_unit) or meta["default_unit"]

        date_fmt: str | None = None
        date_conf = 1.0
        if spec.is_date:
            best_fmt, date_conf = _best_choice(date_probs.get(cname), allowed=("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY"))
            date_fmt = best_fmt or "YYYY-MM-DD"

        gmap: str | None = None
        if slot == "gender":
            best_gmap, _ = _best_choice(gender_probs.get(cname), allowed=("M_F", "NAM_NU", "NUM_1_2", "NUM_0_1"))
            gmap = best_gmap or "AUTO"

        in_conflict = cname in conflicts
        low_conf = assigned_prob < conf_threshold
        tight_margin = margin < margin_threshold
        ambiguous_ignore = slot == "unmapped_ignore" and len(ranked) > 1 and ranked[1][1] > 0.25 and ranked[0][0] != "unmapped_ignore"
        unit_uncertain = spec.is_measurement and len(MEASUREMENT_SLOT_META[slot]["allowed_units"]) > 1 and unit_conf < 0.65
        date_uncertain = spec.is_date and date_conf < 0.70

        needs_review = bool(low_conf or tight_margin or in_conflict or ambiguous_ignore or unit_uncertain or date_uncertain)

        mappings.append(
            ColumnMapping(
                source_column=cname,
                semantic_slot=slot,
                target_table=spec.target_table,
                unit=unit,
                date_format=date_fmt,
                gender_map=gmap,
                confidence=round(assigned_prob, 4),
                margin=round(margin, 4),
                decided_by=decided_by,  # type: ignore[arg-type]
                needs_review=needs_review,
                conflict=in_conflict,
                top_candidates=top_candidates,
                explanation=f"{spec.description_vi} (p={assigned_prob:.2f}, margin={margin:.2f})",
            )
        )
    return mappings


def _apply_pairwise_checks(profile: TableProfile, assigned: dict[str, str], conflicts: set[str]) -> None:
    inv = {slot: col for col, slot in assigned.items() if slot != "unmapped_ignore"}

    for pair in profile.pairwise_hints.get("bp_pairs", []):
        hi, lo = pair["higher"], pair["lower"]
        if assigned.get(hi) == "meas_diastolic_bp" and assigned.get(lo) == "meas_systolic_bp":
            assigned[hi], assigned[lo] = "meas_systolic_bp", "meas_diastolic_bp"
            conflicts.update((hi, lo))

    for pair in profile.pairwise_hints.get("range_pairs", []):
        lo, hi = pair["low"], pair["high"]
        if assigned.get(lo) == "meas_lvef_range_high" and assigned.get(hi) == "meas_lvef_range_low":
            assigned[lo], assigned[hi] = "meas_lvef_range_low", "meas_lvef_range_high"
            conflicts.update((lo, hi))

    for pair in profile.pairwise_hints.get("date_pairs", []):
        if pair.get("relation") != "ordered":
            continue
        earlier, later = pair["earlier"], pair["later"]
        if assigned.get(earlier) == "drug_end_date" and assigned.get(later) == "drug_start_date":
            assigned[earlier], assigned[later] = "drug_start_date", "drug_end_date"
            conflicts.update((earlier, later))
        elif assigned.get(earlier) == "condition_end_date" and assigned.get(later) == "event_date":
            assigned[earlier], assigned[later] = "event_date", "condition_end_date"
            conflicts.update((earlier, later))

    # Flag when both drug_start_date and event_date exist and look swapped? No need unless explicit conflict.
    _ = inv
