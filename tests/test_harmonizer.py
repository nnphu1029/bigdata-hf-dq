"""Offline unit tests for Harmonization Agent (profiler, solver, orchestrator, SQL compiler)."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import pandas as pd

from agent.harmonizer.backends.base import LLMRefineResult
from agent.harmonizer.backends.decision_http import JevDecisionBackend
from agent.harmonizer.backends.heuristic import HeuristicDecisionBackend
from agent.harmonizer.backends.llm_backends import GoogleAIStudioLLMBackend, OpenAICompatibleLLMBackend
from agent.harmonizer.catalog import normalize_ascii_unit
from agent.harmonizer.models import ColumnMapping, HarmonizationMetrics, MappingSpec
from agent.harmonizer.orchestrator import HarmonizationOrchestrator, create_orchestrator_from_env
from agent.harmonizer.profiler import profile_dataframe
from agent.harmonizer.solver import solve_table_assignment
from agent.harmonizer.sql_compiler import compile_bronze_to_cdm_sql, validate_mapping_spec
from generator.single_source import build_single_source_dataset


class _MockLLMBackend:
    name = "mock_llm"

    def __init__(self, overrides: dict[str, dict]):
        self.overrides = overrides
        self.called_columns: list[str] = []

    def map_columns(self, profile, target_columns, draft_mappings=None):
        self.called_columns.extend(target_columns)
        decisions = {c: self.overrides[c] for c in target_columns if c in self.overrides}
        return LLMRefineResult(decisions=decisions, latency_ms=12.5, input_tokens=150, output_tokens=60, backend_name=self.name)


class ProfilerAndCatalogTests(unittest.TestCase):
    def test_ascii_unit_normalization_handles_unicode_micro(self):
        self.assertEqual(normalize_ascii_unit("µmol/L"), "umol/L")
        self.assertEqual(normalize_ascii_unit("μmol/L"), "umol/L")
        self.assertEqual(normalize_ascii_unit("meq/l"), "mEq/L")
        self.assertEqual(normalize_ascii_unit("mmhg"), "mmHg")

    def test_profiler_detects_pairwise_bp_dates_and_empty_columns(self):
        ds = build_single_source_dataset(200, seed=7, preset="unseen_vn_abbrev")
        df = ds["df"].copy()
        df["all_empty"] = None
        df["garbage_num"] = "not_a_number"
        prof = profile_dataframe(df, source_name="unseen_test", sample_rows=150)

        self.assertEqual(prof.sample_size, 150)
        by_name = {c.name: c for c in prof.columns}
        self.assertEqual(by_name["all_empty"].inferred_dtype, "empty")
        self.assertEqual(by_name["ngay_vv"].inferred_dtype, "date")
        self.assertGreater(by_name["ngay_vv"].regex_rates["date_dmy_only"], 0.1)

        bp_pairs = prof.pairwise_hints["bp_pairs"]
        self.assertTrue(any(p["higher"] == "ha_tt" and p["lower"] == "ha_ttr" for p in bp_pairs))

        state_json = prof.to_compact_state_text()
        self.assertLess(len(state_json), 12000)


class SolverAndOrchestratorTests(unittest.TestCase):
    def test_solver_prevents_unique_collisions_and_swaps_inverted_bp(self):
        ds = build_single_source_dataset(150, seed=11, preset="eu_si_hospital")
        prof = profile_dataframe(ds["df"], source_name="eu_test")

        slot_probs = {}
        for c in prof.columns:
            p = {s: 0.001 for s in ("source_record_id", "person_source_value", "gender", "year_of_birth", "event_date", "meas_systolic_bp", "meas_diastolic_bp", "unmapped_ignore")}
            if c.name == "systolic_bp_mmhg":
                p["meas_diastolic_bp"] = 0.90  # intentionally inverted!
                p["meas_systolic_bp"] = 0.05
            elif c.name == "diastolic_bp_mmhg":
                p["meas_systolic_bp"] = 0.90
                p["meas_diastolic_bp"] = 0.05
            elif c.name == "record_id":
                p["source_record_id"] = 0.95
            elif c.name == "patient_id":
                p["source_record_id"] = 0.60
                p["person_source_value"] = 0.35
            else:
                p["unmapped_ignore"] = 0.95
            slot_probs[c.name] = p

        mappings = solve_table_assignment(prof, slot_probs, conf_threshold=0.80, margin_threshold=0.20)
        by_col = {m.source_column: m for m in mappings}

        # Unique slots cannot collide
        non_ignore = [m.semantic_slot for m in mappings if m.semantic_slot != "unmapped_ignore"]
        self.assertEqual(len(non_ignore), len(set(non_ignore)))

        # SBP/DBP must be corrected by pairwise check and flagged for review
        self.assertEqual(by_col["systolic_bp_mmhg"].semantic_slot, "meas_systolic_bp")
        self.assertEqual(by_col["diastolic_bp_mmhg"].semantic_slot, "meas_diastolic_bp")
        self.assertTrue(by_col["systolic_bp_mmhg"].conflict)
        self.assertTrue(by_col["systolic_bp_mmhg"].needs_review)

    def test_orchestrator_hybrid_only_escalates_uncertain_columns(self):
        ds = build_single_source_dataset(200, seed=42, preset="unseen_vn_abbrev")
        prof = profile_dataframe(ds["df"], source_name="unseen_hybrid")
        mock_llm = _MockLLMBackend({
            "pstm": {"semantic_slot": "meas_lvef", "unit": "%", "confidence": 0.97, "explanation": "LVEF"},
            "cre_ht": {"semantic_slot": "meas_creatinine", "unit": "umol/L", "confidence": 0.96, "explanation": "Creatinine"},
            "ha_tt": {"semantic_slot": "meas_systolic_bp", "unit": "mmHg", "confidence": 0.98, "explanation": "SBP"},
            "ha_ttr": {"semantic_slot": "meas_diastolic_bp", "unit": "mmHg", "confidence": 0.98, "explanation": "DBP"},
        })
        orch = HarmonizationOrchestrator(llm_backend=mock_llm, conf_threshold=0.80, margin_threshold=0.20)
        spec = orch.propose_mapping(prof, mode="hybrid")

        self.assertGreater(spec.metrics.system1_resolved, 0)
        self.assertGreater(spec.metrics.escalated_to_llm, 0)
        self.assertLess(spec.metrics.escalated_to_llm, len(prof.columns))
        self.assertEqual(spec.metrics.escalated_to_llm, len(mock_llm.called_columns))


class SQLCompilerSafetyTests(unittest.TestCase):
    def test_validate_and_compile_handles_injection_names_nonfinite_and_constraints(self):
        evil_date_col = 'ngày nhập; DROP TABLE cdm.person; --'
        avail = ["pid", "gt", "ns", evil_date_col, "icd", "cre", "rx", "rx_end"]
        spec = MappingSpec(
            source_name="evil.csv",
            mappings=[
                ColumnMapping(source_column="pid", semantic_slot="person_source_value", target_table="cdm.person", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column="gt", semantic_slot="gender", target_table="cdm.person", gender_map="NAM_NU", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column="ns", semantic_slot="year_of_birth", target_table="cdm.person", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column=evil_date_col, semantic_slot="event_date", target_table="cdm.condition_occurrence", date_format="DD/MM/YYYY", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column="icd", semantic_slot="condition_code", target_table="cdm.condition_occurrence", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column="cre", semantic_slot="meas_creatinine", target_table="cdm.measurement", unit="µmol/L", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column="rx", semantic_slot="drug_code", target_table="cdm.drug_exposure", confidence=0.99, margin=0.9, decided_by="system1"),
                ColumnMapping(source_column="rx_end", semantic_slot="drug_end_date", target_table="cdm.drug_exposure", date_format="YYYY-MM-DD", confidence=0.99, margin=0.9, decided_by="system1"),
            ],
            metrics=HarmonizationMetrics(
                mode="hybrid", system1_backend="heuristic", system2_backend="none",
                total_columns=8, system1_resolved=8, escalated_to_llm=0, escalation_rate=0.0, latency_ms=1.0,
            ),
        )
        self.assertEqual(validate_mapping_spec(spec, avail), [])
        sql = compile_bronze_to_cdm_sql(spec, avail)
        self.assertIn(f'"{evil_date_col}"', sql)
        self.assertIn("'umol/L'", sql)
        self.assertIn("'NaN'::double precision", sql)
        self.assertIn("LEFT(", sql)
        self.assertIn("NULL::integer", sql)

    def test_validate_rejects_missing_column_and_duplicate_unique_slot(self):
        spec = MappingSpec(
            source_name="bad.csv",
            mappings=[
                ColumnMapping(source_column="missing_col", semantic_slot="person_source_value", target_table="cdm.person", confidence=0.9, margin=0.5, decided_by="human"),
                ColumnMapping(source_column="col_a", semantic_slot="year_of_birth", target_table="cdm.person", confidence=0.9, margin=0.5, decided_by="human"),
                ColumnMapping(source_column="col_b", semantic_slot="year_of_birth", target_table="cdm.person", confidence=0.9, margin=0.5, decided_by="human"),
            ],
            metrics=HarmonizationMetrics(
                mode="heuristic", system1_backend="heuristic", system2_backend="none",
                total_columns=3, system1_resolved=3, escalated_to_llm=0, escalation_rate=0.0, latency_ms=1.0,
            ),
        )
        errs = validate_mapping_spec(spec, ["col_a", "col_b"])
        self.assertGreaterEqual(len(errs), 3)


class OrchestratorFactoryTests(unittest.TestCase):
    def test_create_orchestrator_accepts_runtime_api_key_overrides(self):
        clean_env = {
            "DECISION_BACKEND": "heuristic",
            "DECISION_API_URL": "",
            "DECISION_API_KEY": "",
            "LLM_BACKEND": "google_ai_studio",
            "LLM_API_URL": "",
            "GOOGLE_AI_STUDIO_API_KEY": "",
            "LLM_API_KEY": "",
        }
        with patch.dict(os.environ, clean_env, clear=False):
            orch_default = create_orchestrator_from_env()
            self.assertIsInstance(orch_default.decision_backend, HeuristicDecisionBackend)
            self.assertIsNone(orch_default.llm_backend)

            orch_google = create_orchestrator_from_env(
                decision_backend_name="liquid_api",
                decision_api_url="https://api.liquid.ai/decisions/v1/systemone",
                decision_api_key="test-dec-key",
                decision_model="d1.3-ultra",
                llm_backend_name="google_ai_studio",
                llm_api_key="test-google-key",
                llm_model="gemini-3.5-flash-lite",
            )
            self.assertIsInstance(orch_google.decision_backend, JevDecisionBackend)
            self.assertEqual(orch_google.decision_backend.api_key, "test-dec-key")
            self.assertIsInstance(orch_google.llm_backend, GoogleAIStudioLLMBackend)
            self.assertEqual(orch_google.llm_backend.api_key, "test-google-key")

            orch_oai = create_orchestrator_from_env(
                llm_backend_name="openai_compatible",
                llm_api_url="https://example.invalid/v1",
                llm_api_key="test-oai-key",
                llm_model="Gemma-4-31B-it",
            )
            self.assertIsInstance(orch_oai.llm_backend, OpenAICompatibleLLMBackend)
            self.assertEqual(orch_oai.llm_backend.api_key, "test-oai-key")


if __name__ == "__main__":
    unittest.main()
