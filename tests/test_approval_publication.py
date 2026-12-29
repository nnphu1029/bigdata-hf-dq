"""Approval publication, recovery and concurrency tests."""

import hashlib
import io
import threading
import unittest

from copy import deepcopy
from datetime import datetime, timezone
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from botocore.exceptions import ClientError

import test_approval_builder as fixtures

from lakehouse import approval_builder
from lakehouse import approval_publication
from lakehouse import approval_recovery
from lakehouse import approval_service

from lakehouse.approval_contract import (
    approval_prefix,
    publication_keys,
)

from lakehouse.approval_identity import (
    build_request_identity,
    request_key,
)

from lakehouse.approval_reader import (
    read_published_approval,
)

from lakehouse.approval_recovery import (
    ApprovalConflictError,
    claim_request,
    write_or_reuse,
)

from lakehouse.review_contract import BatchReviewRequest


class MemoryS3:
    """Thread-safe, minimal S3 test double."""

    def __init__(self):
        self.objects = {}
        self.lock = threading.RLock()
        self.calls = Counter()
        self.fail_suffix = None
        self.fail_count = 0
        self.conflict_count = 0

    @staticmethod
    def error(code, status, operation):
        return ClientError(
            {
                "Error": {"Code": code},
                "ResponseMetadata": {
                    "HTTPStatusCode": status
                },
            },
            operation,
        )

    def put_object(self, **kwargs):

        with self.lock:

            self.calls["PUT"] += 1

            key = (
                kwargs["Bucket"],
                kwargs["Key"],
            )

            if self.conflict_count:
                self.conflict_count -= 1
                raise self.error(
                    "ConditionalRequestConflict",
                    409,
                    "PutObject",
                )

            if (
                self.fail_count
                and self.fail_suffix
                and key[1].endswith(self.fail_suffix)
            ):
                self.fail_count -= 1
                raise self.error(
                    "InternalError",
                    500,
                    "PutObject",
                )

            if kwargs.get("IfNoneMatch") != "*":
                raise AssertionError(
                    "Unconditional write is forbidden"
                )

            if key in self.objects:
                raise self.error(
                    "PreconditionFailed",
                    412,
                    "PutObject",
                )

            body = kwargs["Body"]

            if hasattr(body, "read"):
                body = body.read()

            body = bytes(body)

            etag = '"' + hashlib.md5(body).hexdigest() + '"'

            self.objects[key] = {
                "payload": body,
                "ETag": etag,
                "LastModified": datetime.now(timezone.utc),
                "Metadata": deepcopy(
                    kwargs.get("Metadata", {})
                ),
            }

            return {"ETag": etag}

    def get_object(self, **kwargs):

        with self.lock:

            self.calls["GET"] += 1

            key = (
                kwargs["Bucket"],
                kwargs["Key"],
            )

            if key not in self.objects:
                raise self.error(
                    "NoSuchKey",
                    404,
                    "GetObject",
                )

            item = self.objects[key]

            if (
                kwargs.get("IfMatch")
                and kwargs["IfMatch"] != item["ETag"]
            ):
                raise self.error(
                    "PreconditionFailed",
                    412,
                    "GetObject",
                )

            return {
                "Body": io.BytesIO(item["payload"]),
                "ContentLength": len(item["payload"]),
                "ETag": item["ETag"],
                "LastModified": item["LastModified"],
                "Metadata": deepcopy(item["Metadata"]),
            }

    def head_object(self, **kwargs):

        response = self.get_object(**kwargs)
        response["Body"].close()
        response.pop("Body")

        return response

    def list_objects_v2(self, **kwargs):

        with self.lock:

            self.calls["LIST"] += 1

            keys = sorted(
                key
                for bucket, key in self.objects
                if bucket == kwargs["Bucket"]
                and key.startswith(
                    kwargs.get("Prefix", "")
                )
            )

            keys = keys[:kwargs.get("MaxKeys", 1000)]

            return {
                "Contents": [
                    {"Key": key} for key in keys
                ],
                "KeyCount": len(keys),
            }


class ApprovalPublicationTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.ApprovalBuilderTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

        self.s3 = MemoryS3()

        self.request = BatchReviewRequest.model_validate(
            self.fixture.payload
        )

        self.key = "approval-test-key-0001"

        self.verification = patch.object(
            approval_publication.approval_verification,
            "verify_batch_approvals",
            return_value={"status": "VERIFIED"},
        )

        self.verification.start()
        self.addCleanup(self.verification.stop)

    def identity(self, request=None, **kwargs):

        options = {
            "reviewer": "reviewer_01",
            "reason_code": "MAPPING_CONFIRMED",
            "idempotency_key": self.key,
        }

        options.update(kwargs)

        return build_request_identity(
            request or self.request,
            **options,
        )

    def submit(self, request=None, **kwargs):

        options = {
            "reviewer": "reviewer_01",
            "reason_code": "MAPPING_CONFIRMED",
            "idempotency_key": self.key,
        }

        options.update(kwargs)

        return approval_service.submit_approval(
            self.s3,
            request or self.request,
            **options,
        )

    def marker_key(self):

        identity = self.identity()

        return publication_keys(
            identity.source,
            identity.batch_id,
            identity.approval_id,
        )[1]

    def assert_not_published(self):

        self.assertNotIn(
            ("silver", self.marker_key()),
            self.s3.objects,
        )

    # Group I/J: Contract and idempotency.

    def test_I01_invalid_reviewer(self):

        with self.assertRaises(ValueError):
            self.identity(reviewer="invalid\nreviewer")

    def test_I01_unicode_reviewer(self):
        identity = self.identity(
            reviewer="Nguyễn Ngọc Phú",
        )
        self.assertEqual(
            identity.audit.reviewer,
            "Nguyễn Ngọc Phú",
        )

    def test_I02_invalid_reason(self):

        with self.assertRaises(ValueError):
            self.identity(reason_code="UNKNOWN")

    def test_J01_stable_identity(self):

        first = self.identity()
        second = self.identity()

        self.assertEqual(
            first.approval_id,
            second.approval_id,
        )

        self.assertEqual(
            first.audit.request_sha256,
            second.audit.request_sha256,
        )

    def test_J02_different_key(self):

        self.assertNotEqual(
            self.identity().approval_id,
            self.identity(
                idempotency_key="another-key-00000001"
            ).approval_id,
        )

    def test_J03_different_reviewer(self):

        self.assertNotEqual(
            self.identity().approval_id,
            self.identity(
                reviewer="reviewer_02"
            ).approval_id,
        )

    def test_J04_invalid_key(self):

        with self.assertRaises(ValueError):
            self.identity(idempotency_key="short")

    def test_J05_timestamp_recovery(self):

        first = claim_request(
            self.s3,
            self.identity(),
        )

        second = claim_request(
            self.s3,
            self.identity(),
        )

        self.assertEqual(first, second)
        self.assertEqual(len(self.s3.objects), 1)

    def test_J06_changed_reason_rejected(self):

        claim_request(
            self.s3,
            self.identity(),
        )

        with self.assertRaises(ApprovalConflictError):

            claim_request(
                self.s3,
                self.identity(
                    reason_code="MAPPING_CORRECTED"
                ),
            )

    def test_J07_changed_request_rejected(self):

        claim_request(
            self.s3,
            self.identity(),
        )

        payload = self.request.model_dump(mode="python")

        payload["datasets"][0]["columns"][0][
            "confirmed"
        ] = True

        changed = BatchReviewRequest.model_validate(
            payload
        )

        with self.assertRaises(ApprovalConflictError):

            claim_request(
                self.s3,
                self.identity(changed),
            )

    def test_J08_dataset_order_independent(self):

        self.fixture.add_dataset("file-0002")
        self.fixture.refresh_manifest()

        payload = deepcopy(self.fixture.payload)

        first = self.identity(
            BatchReviewRequest.model_validate(payload)
        )

        payload["datasets"].reverse()

        second = self.identity(
            BatchReviewRequest.model_validate(payload)
        )

        self.assertEqual(
            first.audit.request_sha256,
            second.audit.request_sha256,
        )

    # Group K: Immutable storage and recovery.

    def test_K01_write_or_reuse(self):

        key = request_key(self.identity())
        value = {"test": 123}

        first = write_or_reuse(
            self.s3, key, value
        )

        second = write_or_reuse(
            self.s3, key, value
        )

        self.assertEqual(first, second)
        self.assertEqual(len(self.s3.objects), 1)

    def test_K02_conflicting_object(self):

        key = request_key(self.identity())

        write_or_reuse(
            self.s3, key, {"value": 1}
        )

        with self.assertRaises(ApprovalConflictError):

            write_or_reuse(
                self.s3, key, {"value": 2}
            )

    def test_K03_corrupted_object(self):

        key = request_key(self.identity())

        write_or_reuse(
            self.s3, key, {"value": 1}
        )

        self.s3.objects[
            ("silver", key)
        ]["payload"] = b'{"value":2}'

        with self.assertRaises(RuntimeError):

            write_or_reuse(
                self.s3, key, {"value": 1}
            )

    def test_K04_conditional_conflict_retry(self):

        self.s3.conflict_count = 2

        with patch.object(
            approval_recovery.time,
            "sleep",
        ) as sleep:

            claim_request(
                self.s3,
                self.identity(),
            )

        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(self.s3.calls["PUT"], 3)

    def test_K05_retry_limit(self):

        self.s3.conflict_count = 10

        with patch.object(
            approval_recovery.time,
            "sleep",
        ):

            with self.assertRaises(ClientError):

                claim_request(
                    self.s3,
                    self.identity(),
                )

        self.assertEqual(self.s3.calls["PUT"], 4)

    def test_K06_size_limit(self):

        with self.assertRaises(ValueError):

            write_or_reuse(
                self.s3,
                request_key(self.identity()),
                {"value": "x" * 1024},
                max_bytes=64,
            )

        self.assertEqual(self.s3.calls["PUT"], 0)

    def test_K07_invalid_prefix(self):

        with self.assertRaises(ValueError):

            write_or_reuse(
                self.s3,
                "unrelated/data.json",
                {"value": 1},
            )

    # Group L: Publication and reader.

    def test_L01_publish_single_dataset(self):

        result = self.submit()

        self.assertTrue(result["published"])
        self.assertEqual(result["dataset_count"], 1)
        self.assertEqual(result["status"], "APPROVED")
        self.assertEqual(len(self.s3.objects), 4)

    def test_L02_publish_multiple_datasets(self):

        self.fixture.add_dataset("file-0002")
        self.fixture.refresh_manifest()

        request = BatchReviewRequest.model_validate(
            self.fixture.payload
        )

        result = self.submit(request)

        self.assertEqual(result["dataset_count"], 2)
        self.assertEqual(len(self.s3.objects), 5)

    def test_L03_published_retry(self):

        first = self.submit()
        before = deepcopy(self.s3.objects)

        second = self.submit()

        self.assertEqual(
            first["approval_id"],
            second["approval_id"],
        )

        self.assertEqual(self.s3.objects, before)

    def test_L04_missing_marker(self):

        result = self.submit()

        del self.s3.objects[
            ("silver", self.marker_key())
        ]

        with self.assertRaises(ClientError):

            read_published_approval(
                self.s3,
                result["source"],
                result["batch_id"],
                result["approval_id"],
            )

    def test_L05_missing_dataset(self):

        self.submit()

        key = next(
            key for key in self.s3.objects
            if "/datasets/" in key[1]
        )

        del self.s3.objects[key]

        with self.assertRaises(ClientError):
            self.submit()

    def test_L06_corrupted_index(self):

        self.submit()

        key = next(
            key for key in self.s3.objects
            if key[1].endswith("/index.json")
        )

        self.s3.objects[key]["payload"] = b"{}"

        with self.assertRaises(
            (ValueError, RuntimeError, ClientError)
        ):
            self.submit()

    def test_L07_missing_request_identity(self):

        result = self.submit()

        del self.s3.objects[
            ("silver", request_key(self.identity()))
        ]

        with self.assertRaises(ClientError):

            read_published_approval(
                self.s3,
                result["source"],
                result["batch_id"],
                result["approval_id"],
            )

    # Group M: Recovery and concurrency.

    def test_M01_dataset_write_failure(self):

        self.s3.fail_suffix = "/datasets/file-0001.json"
        self.s3.fail_count = 1

        with self.assertRaises(ClientError):
            self.submit()

        self.assert_not_published()

        result = self.submit()

        self.assertTrue(result["published"])
        self.assertEqual(len(self.s3.objects), 4)

    def test_M02_index_write_failure(self):

        self.s3.fail_suffix = "/index.json"
        self.s3.fail_count = 1

        with self.assertRaises(ClientError):
            self.submit()

        self.assert_not_published()

        result = self.submit()

        self.assertTrue(result["published"])
        self.assertEqual(len(self.s3.objects), 4)

    def test_M03_marker_write_failure(self):

        self.s3.fail_suffix = "/_SUCCESS"
        self.s3.fail_count = 1

        with self.assertRaises(ClientError):
            self.submit()

        self.assert_not_published()
        self.assertEqual(len(self.s3.objects), 3)

        result = self.submit()

        self.assertTrue(result["published"])
        self.assertEqual(len(self.s3.objects), 4)

    def test_M04_concurrent_same_request(self):

        barrier = threading.Barrier(4)

        def worker(_):
            barrier.wait(timeout=10)
            return self.submit()

        with ThreadPoolExecutor(max_workers=4) as pool:

            results = list(
                pool.map(worker, range(4))
            )

        self.assertEqual(
            len({
                result["approval_id"]
                for result in results
            }),
            1,
        )

        self.assertEqual(len(self.s3.objects), 4)

    def test_M05_independent_versions(self):

        first = self.submit()

        second = self.submit(
            idempotency_key="approval-test-key-0002"
        )

        self.assertNotEqual(
            first["approval_id"],
            second["approval_id"],
        )

        self.assertEqual(len(self.s3.objects), 8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
