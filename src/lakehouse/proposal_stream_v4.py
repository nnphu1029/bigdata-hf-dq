"""Shared streaming verification of proposals."""

import hashlib


def read_proposal_stream(s3, key, stream=None):

    body = s3.get_object(
        Bucket="silver",
        Key=key,
    )["Body"]

    hasher = hashlib.sha256()

    try:
        while True:

            chunk = body.read(1024 * 1024)

            if not chunk:
                break

            hasher.update(chunk)

            if stream is not None:
                stream.write(chunk)

    finally:
        body.close()

    return hasher.hexdigest()
