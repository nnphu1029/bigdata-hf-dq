"""Zero-leakage benchmark suite for the Harmonization Agent across 5 schema presets."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
import numpy as np
import pandas as pd

SOURCE_ROOT = Path(__file__).resolve().parents[2]
ROOT = SOURCE_ROOT.parent
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))
load_dotenv(ROOT / ".env")

from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_dataframe
from generator.single_source import SCHEMA_PRESETS, build_single_source_dataset


def _macro_f1(y_true: list[str], y_pred: list[str]) -> float:
    labels = sorted(set(y_true) | set(y_pred))
    scores: list[float] = []
    for lbl in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == lbl and p == lbl)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != lbl and p == lbl)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == lbl and p != lbl)
        denom = 2 * tp + fp + fn
        scores.append((2.0 * tp / denom) if denom > 0 else 0.0)
    return float(np.mean(scores)) if scores else 0.0


def _expected_calibration_error(confs: list[float], correct: list[int], n_bins: int = 10) -> float:
    if not confs:
        return 0.0
    c_arr = np.asarray(confs, dtype=float)
    y_arr = np.asarray(correct, dtype=float)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for idx in range(n_bins):
        lo, hi = bins[idx], bins[idx + 1]
        mask = (c_arr >= lo) & (c_arr <= hi if idx == n_bins - 1 else c_arr < hi)
        if not np.any(mask):
            continue
        ece += float(np.mean(mask)) * abs(float(np.mean(y_arr[mask])) - float(np.mean(c_arr[mask])))
    return float(ece)


def evaluate_case(orchestrator, mode: str, case_name: str, dataset: dict) -> dict:
    df = dataset["df"]
    gt = dataset["ground_truth_mapping"]
    profile = profile_dataframe(df, source_name=case_name, sample_rows=1000)
    spec = orchestrator.propose_mapping(profile, mode=mode, source_table="bronze.raw_source")

    y_true: list[str] = []
    y_pred: list[str] = []
    confs: list[float] = []
    correct_flags: list[int] = []
    unit_total = 0
    unit_ok = 0
    date_total = 0
    date_ok = 0
    mismatches: list[dict] = []

    for m in spec.mappings:
        truth = gt[m.source_column]
        t_slot = truth["semantic_slot"]
        y_true.append(t_slot)
        y_pred.append(m.semantic_slot)
        is_ok = int(m.semantic_slot == t_slot)
        confs.append(m.confidence)
        correct_flags.append(is_ok)
        if not is_ok:
            mismatches.append({
                "col": m.source_column,
                "true_slot": t_slot,
                "pred_slot": m.semantic_slot,
                "decided_by": m.decided_by,
                "conf": m.confidence,
            })
        if truth.get("unit"):
            unit_total += 1
            if m.unit == truth["unit"]:
                unit_ok += 1
        if truth.get("date_format"):
            date_total += 1
            if m.date_format == truth["date_format"]:
                date_ok += 1

    slot_acc = sum(correct_flags) / max(1, len(correct_flags))
    return {
        "case": case_name,
        "preset": dataset["preset"],
        "mode": mode,
        "system1_backend": spec.metrics.system1_backend,
        "system2_backend": spec.metrics.system2_backend,
        "n_columns": len(spec.mappings),
        "top1_slot_accuracy": round(slot_acc, 4),
        "macro_f1": round(_macro_f1(y_true, y_pred), 4),
        "unit_accuracy": round(unit_ok / max(1, unit_total), 4),
        "date_format_accuracy": round(date_ok / max(1, date_total), 4),
        "ece": round(_expected_calibration_error(confs, correct_flags), 4),
        "escalation_rate": spec.metrics.escalation_rate,
        "escalated_cols": spec.metrics.escalated_to_llm,
        "latency_ms": spec.metrics.latency_ms,
        "input_tokens": spec.metrics.input_tokens,
        "output_tokens": spec.metrics.output_tokens,
        "mismatches": mismatches,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", nargs="+", default=["heuristic", "hybrid", "llm_only"])
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--decision-backend", default=None)
    ap.add_argument("--llm-backend", default=None)
    ap.add_argument("--llm-model", default=None)
    args = ap.parse_args()

    orch = create_orchestrator_from_env(
        decision_backend_name=args.decision_backend,
        llm_backend_name=args.llm_backend,
        llm_model=args.llm_model,
    )

    cases: list[tuple[str, dict]] = []
    for preset_name in SCHEMA_PRESETS:
        cases.append((preset_name, build_single_source_dataset(args.n, args.seed, preset=preset_name)))
    dirty_rates = {
        "missing": 0.15, "range": 0.05, "unit": 0.05,
        "temporal": 0.03, "coding": 0.03, "outlier": 0.03, "duplicate": 0.03,
    }
    cases.append((
        "unseen_vn_abbrev_dirty15",
        build_single_source_dataset(args.n, args.seed + 1, rates=dirty_rates, preset="unseen_vn_abbrev"),
    ))

    results: list[dict] = []
    for mode in args.modes:
        if mode == "llm_only" and orch.llm_backend is None:
            print(f"[SKIP] mode={mode} because LLM_BACKEND is not configured.")
            continue
        for case_name, ds in cases:
            row = evaluate_case(orch, mode, case_name, ds)
            results.append(row)
            print(
                f"[{row['mode']:9s}] {row['case']:25s} | "
                f"acc={row['top1_slot_accuracy']:.3f} f1={row['macro_f1']:.3f} "
                f"unit={row['unit_accuracy']:.3f} date={row['date_format_accuracy']:.3f} "
                f"esc={row['escalation_rate']:.0%} {row['latency_ms']:.0f}ms "
                f"tok=({row['input_tokens']}/{row['output_tokens']})"
            )
            if row["mismatches"]:
                print(f"    mismatches: {row['mismatches']}")

    df = pd.DataFrame([{k: v for k, v in r.items() if k != "mismatches"} for r in results])
    out_dir = ROOT / "outputs" / "runs" / "harmonization_benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"summary_{stamp}.csv"
    json_path = out_dir / f"details_{stamp}.json"
    df.to_csv(csv_path, index=False)
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== AGGREGATE BY MODE ===")
    agg = df.groupby("mode", as_index=False)[
        ["top1_slot_accuracy", "macro_f1", "unit_accuracy", "date_format_accuracy", "ece", "escalation_rate", "latency_ms", "input_tokens", "output_tokens"]
    ].mean().round(4)
    print(agg.to_string(index=False))
    print(f"\nSaved: {csv_path} & {json_path}")


if __name__ == "__main__":
    main()
