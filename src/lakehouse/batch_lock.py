import fcntl

from contextlib import contextmanager
from pathlib import Path

from lakehouse import landing


LOCK_DIR = Path("/data/medharmoniq/locks")


@contextmanager
def batch_lock(source, batch_id):
    # Validate source and batch ID.
    landing.batch_prefix(source, batch_id)

    LOCK_DIR.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700
    )

    path = LOCK_DIR / f"{source}-{batch_id}.lock"

    with path.open("a+") as handle:

        try:
            fcntl.flock(
                handle.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError as exc:
            raise RuntimeError(
                f"Batch already processing: {batch_id}"
            ) from exc

        try:
            yield

        finally:
            fcntl.flock(
                handle.fileno(),
                fcntl.LOCK_UN
            )
