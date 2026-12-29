import unittest
from unittest.mock import patch

from api.services.system_logs import (
    DAGS,
    fetch_logs,
    paginate_events,
)


class LogPaginationTests(unittest.TestCase):

    def test_multiple_pages(self):
        content = [
            {"level": "error", "event": "ERROR Failure"}
            for _ in range(450)
        ]

        first, offset = paginate_events(content)
        self.assertEqual((len(first), offset), (200, 200))

        second, offset = paginate_events(content, offset)
        self.assertEqual((len(second), offset), (200, 400))

        third, offset = paginate_events(content, offset)
        self.assertEqual((len(third), offset), (50, None))

        self.assertEqual(
            len(first + second + third), 450,
        )

    def test_exact_boundary(self):
        content = [
            {"level": "error", "event": "ERROR Failure"}
            for _ in range(200)
        ]

        events, offset = paginate_events(content)

        self.assertEqual(len(events), 200)
        self.assertIsNone(offset)

    def test_filtered_events(self):
        content = [
            {"level": "info", "event": "INFO Ignored"},
            {"level": "error", "event": "ERROR Failure"},
        ] * 250

        first, offset = paginate_events(content)
        second, end = paginate_events(content, offset)

        self.assertEqual(len(first), 200)
        self.assertEqual(len(second), 50)
        self.assertIsNone(end)

    def test_empty_page(self):
        self.assertEqual(
            paginate_events([]), ([], None),
        )

    @patch("api.services.system_logs.get_airflow_client")
    @patch("api.services.system_logs.fetch_tasks")
    def test_upstream_cursor(self, tasks, client):
        tasks.return_value = {
            "tasks": [{
                "task_id": "test_task",
                "try_number": 1,
            }],
        }

        client.return_value.get_authenticated.return_value = {
            "content": [
                {"level": "error", "event": "ERROR Failure"}
            ],
            "continuation_token": "next-page",
        }

        result = fetch_logs(
            next(iter(DAGS)),
            "test_run",
            "test_task",
            1,
            token="current-page",
        )

        self.assertTrue(result["has_more"])
        self.assertEqual(result["next_token"], "next-page")
        self.assertEqual(result["next_offset"], 0)

        params = (
            client.return_value.get_authenticated
            .call_args.kwargs["params"]
        )

        self.assertEqual(params["token"], "current-page")
        self.assertEqual(params["full_content"], "false")

    @patch("api.services.system_logs.get_airflow_client")
    @patch("api.services.system_logs.fetch_tasks")
    def test_local_offset_before_upstream(self, tasks, client):
        tasks.return_value = {
            "tasks": [{
                "task_id": "test_task",
                "try_number": 1,
            }],
        }

        client.return_value.get_authenticated.return_value = {
            "content": [
                {"level": "error", "event": "ERROR Failure"}
                for _ in range(250)
            ],
            "continuation_token": "next-page",
        }

        result = fetch_logs(
            next(iter(DAGS)),
            "test_run",
            "test_task",
            1,
        )

        self.assertEqual(result["returned_events"], 200)
        self.assertTrue(result["has_more"])
        self.assertIsNone(result["next_token"])
        self.assertEqual(result["next_offset"], 200)


if __name__ == "__main__":
    unittest.main()
