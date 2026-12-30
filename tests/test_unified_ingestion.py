import unittest
from unittest.mock import patch

from api.schemas import IngestionRequest
from api.services.airflow_errors import AirflowNotFoundError
from api.services.ingestion_service import (
    DAG_ID,
    MAPPING_DAG_ID,
    IngestionPhaseError,
    SUPPORTED_DAGS,
    resolve_identity,
    trigger_ingestion,
)
from api.services.idempotency import build_ingestion_run_id
from api.services.pipeline_status_service import (
    PipelineSnapshot,
    REQUIRED_TASKS,
    TASK_ORDER,
    restore_request,
)
from api.services.pipeline_status_normalizer import (
    build_pipeline_status,
)
from api.services.system_activity import DAGS


class UnifiedIngestionTests(unittest.TestCase):

    def setUp(self):
        self.run_id = build_ingestion_run_id(
            "unified-ingestion-test-001"
        )

    def request(self, phase):
        if phase == "mapping":
            return IngestionRequest(
                uploaded=True,
                phase=phase,
                source="vn_hospital",
                batch_id="a" * 32,
            )

        return IngestionRequest(
            uploaded=False,
            phase=phase,
            n=100,
        )

    @patch("api.services.ingestion_service.validate_batch")
    @patch("api.services.ingestion_service.get_airflow_client")
    def test_separate_routing(self, get_client, validate_batch):
        client = get_client.return_value
        client.get_dag_run.side_effect = AirflowNotFoundError()
        client.trigger_dag.return_value = {
            "run": {"state": "queued"},
            "reused": False,
        }

        for phase, expected_dag in (
            ("bronze", DAG_ID),
            ("mapping", MAPPING_DAG_ID),
        ):
            with self.subTest(phase=phase):
                request = self.request(phase)
                response = trigger_ingestion(request, self.run_id)

                self.assertEqual(response.dag_id, expected_dag)
                self.assertEqual(response.phase, phase)

                client.trigger_dag.assert_called_with(
                    expected_dag, self.run_id,
                    request.to_airflow_conf()
                )

        with self.assertRaises(IngestionPhaseError):
            trigger_ingestion(self.request("all"), self.run_id)

    def test_identity_stability(self):
        for phase in ("all", "bronze", "mapping"):
            request = self.request(phase)
            first = resolve_identity(request, self.run_id)
            second = resolve_identity(request, self.run_id)

            self.assertEqual(first, second)

            if phase == "bronze":
                self.assertIsNone(first["proposal_id"])
            else:
                self.assertIsNotNone(first["proposal_id"])

    def test_idempotency(self):
        key = "unified-ingestion-test-001"

        self.assertEqual(
            build_ingestion_run_id(key),
            build_ingestion_run_id(key),
        )

        self.assertNotEqual(
            build_ingestion_run_id(key),
            build_ingestion_run_id(
                "unified-ingestion-test-002"
            ),
        )

    def test_restore_request(self):
        for phase in ("all", "bronze", "mapping"):
            request = self.request(phase)
            restored = restore_request(
                request.to_airflow_conf()
            )

            self.assertEqual(
                restored.to_airflow_conf(),
                request.to_airflow_conf(),
            )

    def snapshot(self, phase, required_state="success"):
        request = self.request(phase)
        identity = resolve_identity(request, self.run_id)

        tasks = {
            task: {
                "state": (
                    required_state
                    if task in REQUIRED_TASKS[phase]
                    else "skipped"
                )
            }
            for task in TASK_ORDER
        }

        return PipelineSnapshot(
            dag_id=DAG_ID,
            run_id=self.run_id,
            request=request,
            source=identity["source"],
            batch_id=identity["batch_id"],
            proposal_id=identity["proposal_id"],
            run={"state": "success"},
            tasks=tasks,
        )

    def test_success_with_expected_skips(self):
        for phase in ("all", "bronze", "mapping"):
            with self.subTest(phase=phase):
                status = build_pipeline_status(
                    self.snapshot(phase)
                )

                self.assertEqual(status.state, "success")
                self.assertTrue(status.terminal)
                self.assertEqual(status.progress.percent, 100)
                self.assertEqual(
                    status.progress.required_tasks,
                    len(REQUIRED_TASKS[phase]),
                )

    def test_unexpected_skip_rejected(self):
        for phase in ("all", "bronze", "mapping"):
            status = build_pipeline_status(
                self.snapshot(phase, "skipped")
            )

            self.assertEqual(status.state, "failed")

    def test_incomplete_execution(self):
        status = build_pipeline_status(
            self.snapshot("all", "running")
        )

        self.assertEqual(status.state, "unknown")
        self.assertFalse(status.terminal)

    def test_monitoring_registry(self):
        self.assertIn("medharmoniq_harmonization_pipeline", DAGS)
        self.assertIn(DAG_ID, DAGS)

    def test_legacy_status_compatibility(self):
        self.assertEqual(len(SUPPORTED_DAGS), 3)
        self.assertIn(
            "medharmoniq_bronze_pipeline",
            SUPPORTED_DAGS,
        )
        self.assertIn(
            "medharmoniq_mapping_pipeline",
            SUPPORTED_DAGS,
        )


if __name__ == "__main__":
    unittest.main()
