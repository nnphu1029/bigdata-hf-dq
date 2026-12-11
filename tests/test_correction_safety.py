"""Offline safety regression tests for Correction Agent (no PostgreSQL server required).

Run with:
  PYTHONPATH=src python -m unittest discover -s tests -p "test_correction_safety.py" -v
These tests validate logic, not PostgreSQL transaction behavior.
"""
from __future__ import annotations

import copy
import os
import unittest
from unittest.mock import patch

from agent.correction.engine import _apply_llm
from agent.correction.executor import CorrectionError, _apply_op
from agent.correction.fixers import Ctx, fix_duplicates, fix_birth_components
from agent.correction.llm import LLMAdvice
from agent.correction.models import FixOp, Proposal, validate_proposal_ops


class _Result:
    def __init__(self, rows=None, rowcount=0):
        self.rows, self.rowcount = rows or [], rowcount

    def mappings(self):
        return self

    def __iter__(self):
        return iter(self.rows)


class _DeleteConn:
    """In-memory simulation of just the guarded DELETE SQL, not a database emulator."""
    def __init__(self, rows):
        self.rows = copy.deepcopy(rows)
        self.deletes = 0

    def execute(self, stmt, params=None):
        sql = str(stmt)
        if "SELECT" in sql and "to_jsonb" in sql:
            return _Result([
                {"_id": i, "snapshot": copy.deepcopy(self.rows[i])}
                for i in sorted(params["ids"]) if i in self.rows
            ])
        if sql.startswith("DELETE FROM"):
            import json
            id_ = params["id"]
            expected = json.loads(params["snapshot"])
            if id_ in self.rows and self.rows[id_] == expected:
                del self.rows[id_]
                self.deletes += 1
                return _Result(rowcount=1)
            return _Result(rowcount=0)
        raise AssertionError(f"SQL was not expected in test: {sql}")


def _pair():
    a = {"measurement_id": 101, "person_id": 7, "value_as_number": 35.0,
         "measurement_date": "2026-03-01", "unit_source_value": "%"}
    b = dict(a, measurement_id=102)
    return a, b


class DeleteSafetyTests(unittest.TestCase):
    def test_delete_with_pinned_matching_snapshots(self):
        a, b = _pair()
        op = FixOp("delete", "measurement", 102, new="101", expected_row=b, keeper_row=a)
        op.validate()
        conn = _DeleteConn({101: a, 102: b})
        self.assertTrue(_apply_op(conn, op).startswith("changed:"))
        self.assertEqual(conn.deletes, 1)
        self.assertNotIn(102, conn.rows)

    def test_stale_deleted_row_is_rejected(self):
        a, b = _pair()
        op = FixOp("delete", "measurement", 102, new="101", expected_row=b, keeper_row=a)
        altered = dict(b, value_as_number=40)
        conn = _DeleteConn({101: a, 102: altered})
        with self.assertRaisesRegex(CorrectionError, "đã thay đổi"):
            _apply_op(conn, op)
        self.assertEqual(conn.deletes, 0)

    def test_stale_keeper_is_rejected(self):
        a, b = _pair()
        op = FixOp("delete", "measurement", 102, new="101", expected_row=b, keeper_row=a)
        conn = _DeleteConn({101: dict(a, unit_source_value="fraction"), 102: b})
        with self.assertRaisesRegex(CorrectionError, "đã thay đổi"):
            _apply_op(conn, op)
        self.assertEqual(conn.deletes, 0)

    def test_old_delete_without_snapshot_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "snapshot"):
            FixOp.from_dict({"kind": "delete", "table": "measurement", "record_id": 102, "new": "101"})

    def test_not_identical_rows_cannot_be_deleted(self):
        a, b = _pair()
        with self.assertRaisesRegex(ValueError, "không giống"):
            FixOp("delete", "measurement", 102, new="101",
                  expected_row=dict(b, value_as_number=40), keeper_row=a).validate()

    def test_person_deletion_is_disallowed(self):
        with self.assertRaisesRegex(ValueError, "bệnh nhân"):
            FixOp("delete", "person", 2, new="1").validate()

    def test_delete_candidates_require_all_fields_identical(self):
        a, b = _pair()
        conn = _DeleteConn({101: a, 102: b})
        findings = [(101, {"duplicate_record_ids": [101, 102]}),
                    (102, {"duplicate_record_ids": [101, 102]})]
        result = fix_duplicates(Ctx(conn, "measurement", "MEASUREMENT_DUPLICATE_CANDIDATE", findings))
        self.assertEqual(len(result.ops), 1)
        self.assertEqual(result.risk, "high")
        self.assertEqual(result.ops[0].expected_row, b)
        conn.rows[102]["unit_source_value"] = "fraction"
        result2 = fix_duplicates(Ctx(conn, "measurement", "MEASUREMENT_DUPLICATE_CANDIDATE", findings))
        self.assertFalse(result2.ops)

    def test_no_conflicting_operations(self):
        with self.assertRaisesRegex(ValueError, "trùng"):
            validate_proposal_ops([
                FixOp("update", "measurement", 101, "range_low", "10", "20"),
                FixOp("update", "measurement", 101, "range_low", "10", "30"),
            ])


class TypeAndAgentSafetyTests(unittest.TestCase):
    def test_new_required_null_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "bắt buộc"):
            FixOp("update", "measurement", 7, "measurement_date", "2026-01-01", None).validate()

    def test_invalid_number_or_date_from_llm_is_rejected(self):
        for column, value in [("value_as_number", "abc"), ("value_as_number", "NaN"),
                              ("measurement_date", "2026-99-01")]:
            with self.subTest(column=column, value=value):
                with self.assertRaises(ValueError):
                    FixOp("update", "measurement", 7, column, None, value).validate()

    def test_duplicate_updates_not_allowed(self):
        with self.assertRaises(ValueError):
            validate_proposal_ops([
                FixOp("update", "measurement", 7, "value_as_number", "35", "40"),
                FixOp("update", "measurement", 7, "value_as_number", "40", "50"),
            ])

    def test_llm_cannot_suggest_value_change_without_optin(self):
        class FakeLLM:
            def advise(self, **kw):
                self.last_kwargs = kw
                return LLMAdvice(explanation="Hãy thay giá trị", ops=[
                    {"record_id": 7, "column": "value_as_number", "new": "5000"}
                ], backend="synthetic")
        client = FakeLLM()
        group = {"findings": [(7, {"field_name": "value_as_number"})],
                 "issue_type": "TEST"}
        prop = Proposal("g1", "TEST", "measurement", "manual")
        with patch.dict(os.environ, {"CORRECTION_ALLOW_LLM_EDITS": "0"}):
            _apply_llm(None, client, group, "measurement", prop)
        self.assertFalse(prop.ops)
        self.assertEqual(prop.source, "rule")
        self.assertIsNotNone(client.last_kwargs["draft"])

    def test_birth_components_do_not_crash_on_malformed_text(self):
        class DummyConn:
            def execute(self, stmt, params):
                return _Result([{"_id": 1, "year_of_birth": "1950",
                                 "month_of_birth": "unknown", "day_of_birth": "15"}])
        res = fix_birth_components(Ctx(DummyConn(), "person", "PERSON_BIRTH_COMPONENTS_INVALID", [(1, {})]))
        self.assertEqual(res.skipped, 1)
        self.assertFalse(res.ops)


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value

    def scalar(self):
        return self.value

    def first(self):
        return (self.value,) if self.value is not None else None


class GoldGateSafetyTests(unittest.TestCase):
    def test_gold_gate_refuses_old_dq_after_correction(self):
        from hf_omop_demo import gold

        class FakeConn:
            def exec_driver_sql(self, sql):
                if "SELECT run_id, status, summary_json, finished_at" in sql:
                    class R:
                        def mappings(self):
                            return self
                        def first(self):
                            from datetime import datetime, timezone
                            return {"run_id": "run1", "status": "COMPLETED",
                                    "summary_json": '{"demo_revision":"rev1"}',
                                    "finished_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}
                    return R()
                if "to_regclass('analytics.cdm_correction')" in sql:
                    return _ScalarResult(True)
                raise AssertionError(f"unexpected sql {sql}")

            def execute(self, sql, params=None):
                if "FROM analytics.cdm_correction" in str(sql):
                    return _ScalarResult(True)
                raise AssertionError(f"unexpected query {sql}")

        with patch.object(gold, "demo_revision", return_value="rev1"):
            self.assertIsNone(gold.assess(FakeConn(), threshold=80))


class ManualReviewSafetyTests(unittest.TestCase):
    def test_cannot_mark_manual_proposal_approved_without_execution(self):
        from agent.cdm_stub import review_proposal
        with self.assertRaises(ValueError):
            review_proposal(None, "r", "g", "doc", "approved")

    def test_manual_risk_acceptance_requires_explanation(self):
        from agent.cdm_stub import review_proposal
        with self.assertRaises(ValueError):
            review_proposal(None, "r", "g", "doc", "accepted_risk", reason="ok")


class _One:
    def __init__(self, result):
        self.value = result
        self.rowcount = 1

    def scalar_one(self):
        return self.value

    def first(self):
        return None if self.value is None else (self.value,)

    def mappings(self):
        return self

    def all(self):
        return self.value


class ApplyTransactionMockTests(unittest.TestCase):
    def test_one_corrected_issue_out_of_two_is_not_reported_fully_resolved(self):
        from agent.correction import executor
        from contextlib import contextmanager
        op = FixOp("update", "measurement", 10, "range_low", "100", "10")
        executed = []
        class Conn:
            def execute(self, stmt, params=None):
                sql = str(stmt)
                executed.append((sql, params))
                if "SELECT run_id FROM" in sql:
                    return _One("run")
                if "INSERT INTO analytics.cdm_correction\\n" in sql:
                    return _One(501)
                if "SELECT issue_count" in sql:
                    return _One(2)
                if "SELECT COUNT(DISTINCT issue_id)" in sql:
                    return _One(1)
                return _One(None)

        class Engine:
            @contextmanager
            def begin(self):
                yield Conn()
        with (patch.object(executor, "ensure_correction_tables"),
              patch.object(executor, "_lock"),
              patch.object(executor, "_load_proposal",
                           return_value={"status": "pending", "rule_id": "R",
                                         "ops_json": "[" + op_to_json(op) + "]"}),
              patch.object(executor, "_apply_op", return_value="changed")):
            result = executor.apply_proposal(Engine(), "run", "group", "doctor")
        self.assertTrue(result.ok)
        updates = [(sql, params) for sql, params in executed
                   if "UPDATE analytics.cdm_proposal" in sql]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][1]["applied_status"], "applied_partial")

    def test_stale_apply_rejects_before_ledger_write(self):
        from agent.correction import executor
        from contextlib import contextmanager
        op = FixOp("update", "measurement", 10, "range_low", "100", "10")
        executed = []
        class Conn:
            def execute(self, stmt, params=None):
                sql = str(stmt)
                executed.append(sql)
                if "SELECT run_id FROM" in sql:
                    return _One("run")
                return _One(None)

        class Engine:
            @contextmanager
            def begin(self):
                yield Conn()
        with (patch.object(executor, "ensure_correction_tables"),
              patch.object(executor, "_lock"),
              patch.object(executor, "_load_proposal",
                           return_value={"status": "pending", "rule_id": "R",
                                         "ops_json": "[" + op_to_json(op) + "]"}),
              patch.object(executor, "_apply_op",
                           side_effect=executor.CorrectionError("stale record")),
              patch.object(executor, "_record_failure")):
            result = executor.apply_proposal(Engine(), "run", "group", "doctor")
        self.assertFalse(result.ok)
        self.assertFalse(any("INSERT INTO analytics.cdm_correction" in sql for sql in executed))

    def test_rollback_refuses_newer_correction(self):
        from agent.correction import executor
        from contextlib import contextmanager
        ledger_entry = {
            "correction_id": 12, "table_name": "measurement", "record_id": 10,
            "op": "update", "column_name": "range_low",
            "old_value": "100", "new_value": "10", "row_before": None,
        }
        executed = []
        class Conn:
            def execute(self, stmt, params=None):
                sql = str(stmt)
                executed.append((sql, params))
                if "FROM analytics.cdm_correction" in sql:
                    return _One([ledger_entry])
                if "SELECT EXISTS(" in sql:
                    return _One(True)
                raise AssertionError(sql)
        class Engine:
            @contextmanager
            def begin(self):
                yield Conn()
        with (patch.object(executor, "_lock"),
              patch.object(executor, "_load_proposal",
                           return_value={"applied_status": "applied"})):
            result = executor.rollback_proposal(Engine(), "run", "group", "doctor")
        self.assertFalse(result.ok)
        self.assertIn("mới hơn", result.message)
        self.assertFalse(any("UPDATE cdm." in sql for sql, _ in executed))


def op_to_json(op):
    import json
    from dataclasses import asdict
    return json.dumps(asdict(op))


if __name__ == "__main__":
    unittest.main()
