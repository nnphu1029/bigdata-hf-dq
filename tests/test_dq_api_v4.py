"""Data Quality V4 API regression tests."""

import unittest
from copy import deepcopy
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from botocore.exceptions import ClientError

from api.routers import data_quality as dq
from api.services.airflow_client import AirflowClient
from api.services.airflow_errors import (
    AirflowConflictError,
    AirflowNotFoundError,
    AirflowUnavailableError,
    AirflowResponseError,
    AirflowTriggerUncertainError,
)


PREFIX = dq.PREFIX
KEY = "dq-regression-test-0001"

PAYLOAD = {
    "source": "vn_hospital",
    "batch_id": "a" * 32,
    "approval_id": "b" * 32,
    "attempt_id": "c" * 32,
    "allow_partial": True,
}

RUN_ID, DQ_RUN_ID = dq.build_run_ids(KEY)

CONF = {
    **PAYLOAD,
    "dq_run_id": DQ_RUN_ID,
}

HEADERS = {
    "Idempotency-Key": KEY,
}

RESULT_URL = dq.results_url(CONF)


def airflow_run(state="queued", conf=None):
    return {
        "dag_id": dq.DAG_ID,
        "dag_run_id": RUN_ID,
        "state": state,
        "start_date": None,
        "end_date": None,
        "conf": deepcopy(
            CONF if conf is None else conf
        ),
    }


class TestDQAPI(unittest.TestCase):

    def setUp(self):
        app = FastAPI()
        app.include_router(dq.router)

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

        self.s3 = MagicMock()
        self.airflow = MagicMock()

        self.reader = MagicMock()
        self.reader.return_value.contract = {}

        self.results = MagicMock()
        self.results.return_value.manifest = {
            "status": "PUBLISHED",
            "dq_run_id": DQ_RUN_ID,
            "summary": {
                "total_issues": 475,
                "dq_score_pct": 51.8,
            },
        }

        mocks = {
            "get_s3_client": MagicMock(
                return_value=self.s3
            ),
            "get_airflow_client": MagicMock(
                return_value=self.airflow
            ),
            "DQReader": self.reader,
            "DQResultsReader": self.results,
        }

        for name, value in mocks.items():
            patcher = patch.object(dq, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.airflow.trigger_dag.return_value = {
            "reused": False,
            "run": airflow_run(),
        }

    def submit(self, payload=None, headers=None):
        return self.client.post(
            PREFIX,
            json=PAYLOAD if payload is None else payload,
            headers=HEADERS if headers is None else headers,
        )

    def test_submit_success(self):
        response = self.submit()

        self.assertEqual(response.status_code, 202)

        body = response.json()

        self.assertEqual(body["run_id"], RUN_ID)
        self.assertEqual(body["dq_run_id"], DQ_RUN_ID)
        self.assertEqual(body["state"], "queued")
        self.assertFalse(body["reused"])
        self.assertEqual(body["results_url"], RESULT_URL)

        self.reader.assert_called_once_with(
            s3=self.s3, **CONF
        )

        self.airflow.trigger_dag.assert_called_once_with(
            dq.DAG_ID, RUN_ID, CONF
        )

        self.s3.close.assert_called_once()

    def test_missing_idempotency_key(self):
        response = self.submit(headers={})

        self.assertEqual(response.status_code, 422)
        self.airflow.trigger_dag.assert_not_called()

    def test_invalid_idempotency_key(self):
        response = self.submit(
            headers={"Idempotency-Key": "short"}
        )

        self.assertEqual(response.status_code, 422)
        self.reader.assert_not_called()

    def test_missing_required_fields(self):
        for field in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
        ):
            with self.subTest(field=field):
                payload = deepcopy(PAYLOAD)
                payload.pop(field)

                response = self.submit(payload)

                self.assertEqual(response.status_code, 422)

        self.airflow.trigger_dag.assert_not_called()

    def test_invalid_identifiers(self):
        for field in (
            "batch_id",
            "approval_id",
            "attempt_id",
        ):
            with self.subTest(field=field):
                response = self.submit({
                    **PAYLOAD,
                    field: "../invalid",
                })

                self.assertEqual(response.status_code, 422)

        self.airflow.trigger_dag.assert_not_called()

    def test_invalid_source(self):
        response = self.submit({
            **PAYLOAD,
            "source": "../escape",
        })

        self.assertEqual(response.status_code, 422)

    def test_extra_field_rejected(self):
        response = self.submit({
            **PAYLOAD,
            "unexpected": True,
        })

        self.assertEqual(response.status_code, 422)

    def test_default_partial_policy(self):
        payload = deepcopy(PAYLOAD)
        payload.pop("allow_partial")

        response = self.submit(payload)

        self.assertEqual(response.status_code, 202)

        self.assertFalse(
            self.reader.call_args.kwargs["allow_partial"]
        )

    def test_idempotent_response(self):
        first = self.submit().json()

        self.airflow.trigger_dag.return_value = {
            "reused": True,
            "run": airflow_run(),
        }

        second = self.submit().json()

        self.assertEqual(
            first["run_id"], second["run_id"]
        )

        self.assertEqual(
            first["dq_run_id"], second["dq_run_id"]
        )

        self.assertTrue(second["reused"])

    def test_different_keys(self):
        first = dq.build_run_ids(KEY)
        second = dq.build_run_ids(KEY + "-other")

        self.assertNotEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])

    def test_snapshot_rejected_before_trigger(self):
        self.reader.side_effect = RuntimeError(
            "Partial publication denied"
        )

        response = self.submit()

        self.assertEqual(response.status_code, 409)
        self.airflow.trigger_dag.assert_not_called()
        self.s3.close.assert_called_once()

    def test_snapshot_not_found(self):
        self.reader.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey"}},
            "GetObject",
        )

        response = self.submit()

        self.assertEqual(response.status_code, 404)
        self.airflow.trigger_dag.assert_not_called()

    def test_storage_unavailable(self):
        self.reader.side_effect = ClientError(
            {"Error": {"Code": "503"}},
            "GetObject",
        )

        response = self.submit()

        self.assertEqual(response.status_code, 503)
        self.airflow.trigger_dag.assert_not_called()

    def test_airflow_conflict(self):
        self.airflow.trigger_dag.side_effect = (
            AirflowConflictError("Conflict")
        )

        self.assertEqual(
            self.submit().status_code, 409
        )

    def test_airflow_unavailable(self):
        self.airflow.trigger_dag.side_effect = (
            AirflowUnavailableError("Unavailable")
        )

        self.assertEqual(
            self.submit().status_code, 503
        )

    def test_status_transitions(self):
        for state in (
            "queued",
            "running",
            "success",
            "failed",
        ):
            with self.subTest(state=state):
                self.airflow.get_dag_run.return_value = (
                    airflow_run(state)
                )

                response = self.client.get(
                    f"{PREFIX}/runs/{RUN_ID}"
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.json()["state"], state
                )

                self.assertEqual(
                    response.json()["dq_run_id"], DQ_RUN_ID
                )

                self.assertEqual(
                    response.json()["results_url"],
                    RESULT_URL,
                )

                self.assertEqual(
                    response.headers["cache-control"],
                    "no-store",
                )

    def test_invalid_run_id(self):
        response = self.client.get(
            f"{PREFIX}/runs/invalid%20run"
        )

        self.assertEqual(response.status_code, 422)
        self.airflow.get_dag_run.assert_not_called()

    def test_run_not_found(self):
        self.airflow.get_dag_run.side_effect = (
            AirflowNotFoundError("Missing run")
        )

        response = self.client.get(
            f"{PREFIX}/runs/{RUN_ID}"
        )

        self.assertEqual(response.status_code, 404)

    def test_published_results(self):
        response = self.client.get(RESULT_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["status"], "PUBLISHED"
        )

        self.assertEqual(
            response.headers["cache-control"],
            "no-store",
        )

        self.results.assert_called_once_with(
            s3=self.s3, **CONF
        )

    def test_unpublished_results(self):
        self.results.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey"}},
            "GetObject",
        )

        self.assertEqual(
            self.client.get(RESULT_URL).status_code,
            404,
        )

    def test_modified_publication(self):
        self.results.side_effect = RuntimeError(
            "Manifest changed"
        )

        self.assertEqual(
            self.client.get(RESULT_URL).status_code,
            409,
        )

    def test_partial_results_denied(self):
        self.results.side_effect = RuntimeError(
            "Partial publication denied"
        )

        url = RESULT_URL.replace(
            "allow_partial=true",
            "allow_partial=false",
        )

        self.assertEqual(
            self.client.get(url).status_code, 409
        )

        self.assertFalse(
            self.results.call_args.kwargs["allow_partial"]
        )


class TestAirflowIdempotency(unittest.TestCase):

    def setUp(self):
        # Exercise real trigger logic without network/auth.
        self.client = object.__new__(AirflowClient)

        self.client._authenticated_request = MagicMock()
        self.client.get_dag_run = MagicMock()

    def trigger(self):
        return self.client.trigger_dag(
            dq.DAG_ID,
            RUN_ID,
            CONF,
        )

    def test_new_run(self):
        self.client._authenticated_request.return_value = (
            airflow_run()
        )

        result = self.trigger()

        self.assertFalse(result["reused"])
        self.client.get_dag_run.assert_not_called()

    def test_reuse_existing_run(self):
        self.client._authenticated_request.side_effect = (
            AirflowConflictError("Already exists")
        )

        self.client.get_dag_run.return_value = (
            airflow_run()
        )

        self.assertTrue(self.trigger()["reused"])

    def test_same_key_different_payload(self):
        self.client._authenticated_request.side_effect = (
            AirflowConflictError("Already exists")
        )

        self.client.get_dag_run.return_value = airflow_run(
            conf={
                **CONF,
                "allow_partial": False,
            }
        )

        with self.assertRaises(AirflowConflictError):
            self.trigger()

    def test_reconcile_after_timeout(self):
        self.client._authenticated_request.side_effect = (
            AirflowUnavailableError("Timeout")
        )

        self.client.get_dag_run.return_value = (
            airflow_run("running")
        )

        self.assertTrue(self.trigger()["reused"])

    def test_uncertain_trigger(self):
        self.client._authenticated_request.side_effect = (
            AirflowUnavailableError("Timeout")
        )

        self.client.get_dag_run.side_effect = (
            AirflowNotFoundError("Not found")
        )

        with self.assertRaises(
            AirflowTriggerUncertainError
        ):
            self.trigger()

    def test_wrong_run_identity(self):
        self.client._authenticated_request.return_value = {
            **airflow_run(),
            "dag_run_id": "unexpected",
        }

        with self.assertRaises(AirflowConflictError):
            self.trigger()

    def test_reconcile_invalid_response(self):
        self.client._authenticated_request.side_effect = (
            AirflowResponseError("Invalid response")
        )

        self.client.get_dag_run.return_value = (
            airflow_run()
        )

        self.assertTrue(self.trigger()["reused"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
