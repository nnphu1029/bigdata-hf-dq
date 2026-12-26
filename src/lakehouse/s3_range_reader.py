"""Bounded, seekable S3 reader for Parquet sampling."""

import io
import os

from lakehouse import bronze


DEFAULT_BLOCK_SIZE = 1024 * 1024
DEFAULT_MAX_BYTES = 32 * 1024 * 1024


class S3RangeReader(io.RawIOBase):

    def __init__(
        self,
        s3,
        dataset,
        block_size=DEFAULT_BLOCK_SIZE,
        max_bytes=DEFAULT_MAX_BYTES
    ):
        super().__init__()

        if block_size <= 0 or max_bytes <= 0:
            raise ValueError("Invalid reader limits")

        self.s3 = s3
        self.dataset = dataset
        self.size = dataset["size_bytes"]

        self.block_size = block_size
        self.max_bytes = max_bytes

        self.position = 0
        self.bytes_read = 0
        self.requests = 0

        self.cache_start = -1
        self.cache = b""

        bronze.verify_identity(s3, dataset)

    def readable(self):
        return True

    def seekable(self):
        return True

    def writable(self):
        return False

    def tell(self):
        self._checkClosed()
        return self.position

    def seek(self, offset, whence=os.SEEK_SET):
        self._checkClosed()

        if whence == os.SEEK_SET:
            position = offset

        elif whence == os.SEEK_CUR:
            position = self.position + offset

        elif whence == os.SEEK_END:
            position = self.size + offset

        else:
            raise ValueError("Invalid seek mode")

        if position < 0:
            raise ValueError("Negative seek position")

        self.position = position

        return position

    def _fetch(self, start, length):

        if length <= 0:
            return b""

        if self.bytes_read + length > self.max_bytes:
            raise RuntimeError(
                "Parquet byte budget exceeded"
            )

        end = start + length - 1

        args = {
            "Bucket": bronze.BUCKET,
            "Key": self.dataset["key"],
            "Range": f"bytes={start}-{end}",
            "IfMatch": self.dataset["etag"],
        }

        version = self.dataset.get("version_id")

        if version is not None:
            args["VersionId"] = version

        response = self.s3.get_object(**args)
        body = response["Body"]

        self.requests += 1

        try:
            expected_range = (
                f"bytes {start}-{end}/{self.size}"
            )

            if (
                response.get("ContentRange")
                != expected_range
                or response["ContentLength"] != length
            ):
                raise RuntimeError(
                    "Unexpected S3 range response"
                )

            data = body.read(length)

        finally:
            body.close()

        self.bytes_read += len(data)

        if len(data) != length:
            raise RuntimeError(
                "Incomplete S3 range response"
            )

        return data

    def read(self, size=-1):
        self._checkClosed()

        remaining = max(
            0, self.size - self.position
        )

        if size is None or size < 0:
            size = remaining

        size = min(size, remaining)

        if size == 0:
            return b""

        if size > self.max_bytes:
            raise RuntimeError(
                "Requested read exceeds byte budget"
            )

        start = self.position
        end = start + size

        cache_end = (
            self.cache_start + len(self.cache)
        )

        if (
            self.cache_start <= start
            and end <= cache_end
        ):
            offset = start - self.cache_start

            result = self.cache[
                offset:offset + size
            ]

        elif size >= self.block_size:
            result = self._fetch(start, size)

        else:
            budget = (
                self.max_bytes - self.bytes_read
            )

            length = min(
                max(size, self.block_size),
                self.size - start,
                budget
            )

            if length < size:
                raise RuntimeError(
                    "Parquet byte budget exceeded"
                )

            self.cache = self._fetch(
                start, length
            )

            self.cache_start = start

            result = self.cache[:size]

        self.position += len(result)

        return result

    def readinto(self, buffer):
        data = self.read(len(buffer))

        buffer[:len(data)] = data

        return len(data)

    def close(self):
        self.cache = b""
        super().close()
