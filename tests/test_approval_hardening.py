"""Integrity and ambiguous-write recovery tests."""

import unittest
from unittest.mock import patch

from botocore.exceptions import (
    ClientError,
    ReadTimeoutError,
)

import test_approval_publication as fixtures

from lakehouse import approval_recovery
from lakehouse.approval_identity import request_key
from lakehouse.approval_recovery import (
    claim_request,
    write_or_reuse,
    ApprovalConflictError,
)


class ApprovalHardeningTests(unittest.TestCase):

    def setUp(self):
        self.fixture = fixtures.ApprovalPublicationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.s3 = self.fixture.s3

    def test_N01_storage_publication_timestamp(self):

        result = self.fixture.submit()

        marker = self.s3.objects[
            ("silver", self.fixture.marker_key())
        ]

        self.assertEqual(
            result["published_at"],
            marker["LastModified"].isoformat(),
        )

    def test_N02_request_receipt_present(self):

        result = self.fixture.submit()

        receipt = result["index"].request

        self.assertEqual(
            receipt.key,
            request_key(self.fixture.identity()),
        )

        self.assertEqual(len(receipt.sha256), 64)

    def test_N03_missing_request_not_recreated(self):

        self.fixture.submit()

        key = (
            "silver",
            request_key(self.fixture.identity()),
        )

        del self.s3.objects[key]

        before = self.s3.calls["PUT"]

        with self.assertRaises(ClientError):
            self.fixture.submit()

        self.assertNotIn(key, self.s3.objects)

        self.assertEqual(
            self.s3.calls["PUT"],
            before,
        )

    def test_N04_committed_request_conflict(self):

        self.fixture.submit()

        with self.assertRaises(ApprovalConflictError):
            self.fixture.submit(
                reason_code="MAPPING_CORRECTED"
            )

    def test_N05_lost_put_response(self):

        original = self.s3.put_object

        def ambiguous_put(**kwargs):

            original(**kwargs)

            raise ReadTimeoutError(
                endpoint_url="http://test-storage"
            )

        with patch.object(
            self.s3,
            "put_object",
            side_effect=ambiguous_put,
        ), patch.object(
            approval_recovery.time,
            "sleep",
        ):

            receipt = write_or_reuse(
                self.s3,
                request_key(self.fixture.identity()),
                {"value": 123},
            )

        self.assertEqual(len(self.s3.objects), 1)
        self.assertEqual(self.s3.calls["PUT"], 2)
        self.assertEqual(len(receipt.sha256), 64)

    def test_N06_lost_claim_response(self):

        identity = self.fixture.identity()
        original = self.s3.put_object

        def ambiguous_put(**kwargs):

            original(**kwargs)

            raise ReadTimeoutError(
                endpoint_url="http://test-storage"
            )

        with patch.object(
            self.s3,
            "put_object",
            side_effect=ambiguous_put,
        ), patch.object(
            approval_recovery.time,
            "sleep",
        ):

            stored = claim_request(
                self.s3,
                identity,
            )

        self.assertEqual(stored, identity)
        self.assertEqual(len(self.s3.objects), 1)

    def test_N07_network_retry_limit(self):

        with patch.object(
            self.s3,
            "put_object",
            side_effect=ReadTimeoutError(
                endpoint_url="http://test-storage"
            ),
        ) as put, patch.object(
            approval_recovery.time,
            "sleep",
        ):

            with self.assertRaises(ReadTimeoutError):

                claim_request(
                    self.s3,
                    self.fixture.identity(),
                )

        self.assertEqual(put.call_count, 4)
        self.assertEqual(len(self.s3.objects), 0)

    def test_N08_lost_marker_response(self):

        original = self.s3.put_object

        def ambiguous_marker(**kwargs):

            response = original(**kwargs)

            if kwargs["Key"].endswith("/_SUCCESS"):

                raise ReadTimeoutError(
                    endpoint_url="http://test-storage"
                )

            return response

        with patch.object(
            self.s3,
            "put_object",
            side_effect=ambiguous_marker,
        ), patch.object(
            approval_recovery.time,
            "sleep",
        ):

            result = self.fixture.submit()

        self.assertTrue(result["published"])
        self.assertEqual(len(self.s3.objects), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
