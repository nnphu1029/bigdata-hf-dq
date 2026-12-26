import hashlib
import re


KEY_PATTERN = re.compile(
    r"[A-Za-z0-9_-]{16,128}"
)


def validate_idempotency_key(key: str) -> str:
    if (
        not isinstance(key, str)
        or not KEY_PATTERN.fullmatch(key)
    ):
        raise ValueError(
            "Idempotency-Key must contain 16-128 "
            "letters, digits, underscores or hyphens"
        )

    return key


def build_ingestion_run_id(key: str) -> str:
    key = validate_idempotency_key(key)

    namespace = (
        "medharmoniq:api:v1:"
        "medharmoniq_ingestion_pipeline"
    )

    digest = hashlib.sha256(
        f"{namespace}:{key}".encode("utf-8")
    ).hexdigest()

    return f"api_ingestion_{digest}"
