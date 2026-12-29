import unittest

from api.services.system_logs import normalize_logs


class SystemLogsTests(unittest.TestCase):

    def test_spark_warning(self):
        events = normalize_logs([{
            "level": "info",
            "event": (
                "26/12/29 08:30:00 WARN NativeCodeLoader: "
                "Unable to load native-hadoop library"
            ),
        }])

        self.assertEqual(events, [{
            "level": "WARN",
            "message": "Native Hadoop library unavailable",
        }])

    def test_error_detection(self):
        events = normalize_logs([{
            "level": "info",
            "event": "ERROR java.lang.OutOfMemoryError",
        }])

        self.assertEqual(events, [{
            "level": "ERROR",
            "message": "JVM out of memory",
        }])

    def test_filter_info(self):
        events = normalize_logs([
            {"level": "info", "event": "INFO Starting Spark"},
            {"level": "debug", "event": "DEBUG Internal details"},
            {"level": "trace", "event": "TRACE Internal details"},
        ])

        self.assertEqual(events, [])

    def test_business_results(self):
        events = normalize_logs([
            {"level": "info", "event": "[PASS] Validation"},
            {"level": "info", "event": "RESULT Completed"},
        ])

        self.assertEqual(
            [event["level"] for event in events],
            ["PASS", "RESULT"],
        )

    def test_sanitization(self):
        secret = "private-token-123"

        events = normalize_logs([{
            "level": "error",
            "event": f"ERROR password={secret}",
        }])

        self.assertNotIn(secret, str(events))
        self.assertEqual(
            events[0]["message"],
            "Pipeline error detected",
        )

    def test_structured_warning(self):
        events = normalize_logs([{
            "level": "warning",
            "event": "Connection refused",
        }])

        self.assertEqual(events, [{
            "level": "WARN",
            "message": "Service connection refused",
        }])

    def test_malformed_entries(self):
        self.assertEqual(
            normalize_logs([None, {}, {"event": 123}]),
            [],
        )

    def test_event_limit(self):
        events = normalize_logs([
            {"level": "error", "event": "ERROR Failure"}
            for _ in range(300)
        ])

        self.assertEqual(len(events), 200)


if __name__ == "__main__":
    unittest.main()
