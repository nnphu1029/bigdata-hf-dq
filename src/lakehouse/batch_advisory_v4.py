"""Bounded, metadata-only LLM advisory batches."""

import hashlib
import json
import os
import random
import re
import sqlite3
import time

from pathlib import Path
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx


PROMPT_VERSION = "advisory-batch-v1"

PROMPT = """
Bạn là trợ lý giải thích lỗi chất lượng dữ liệu OMOP 5.4.
Mỗi mục đầu vào là một nhóm lỗi độc lập.

Yêu cầu:
- Giải thích ngắn gọn bằng tiếng Việt, tối đa hai câu mỗi mục.
- Nếu có thao tác tất định, chỉ giải thích thao tác đó.
- Nếu không, giải thích vì sao cần đối chiếu nguồn.
- Không bịa giá trị lâm sàng hoặc bằng chứng.
- Không tạo thao tác sửa lỗi.
- Giữ nguyên key của từng mục.
- Trả về duy nhất một JSON object theo cấu trúc:
{"items":[{"key":"item_0","explanation":"..."}]}
"""


def valid_text(value):
    return (
        isinstance(value, str)
        and 0 < len(value.strip()) <= 800
    )


def parse_batch(raw, expected):
    raw = raw.strip()

    fenced = re.fullmatch(
        r"```(?:json)?\s*(.*?)\s*```",
        raw,
        flags=re.DOTALL | re.IGNORECASE,
    )

    if fenced:
        raw = fenced.group(1)

    document = json.loads(raw)

    if not isinstance(document, dict):
        raise ValueError("Invalid advisory object")

    items = document.get("items")

    if not isinstance(items, list):
        raise ValueError("Invalid advisory items")

    results = {}
    seen = set()
    duplicates = set()

    for item in items:
        if not isinstance(item, dict):
            continue

        key = item.get("key")

        if not isinstance(key, str) or key not in expected:
            continue

        if key in seen:
            duplicates.add(key)
            continue

        seen.add(key)

        if set(item) != {"key", "explanation"}:
            continue

        explanation = item.get("explanation")

        if valid_text(explanation):
            results[key] = explanation.strip()

    for key in duplicates:
        results.pop(key, None)

    return results


def retry_after(response):

    if response is None:
        return 0.0

    value = response.headers.get("Retry-After")

    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                target = parsedate_to_datetime(value)

                if target.tzinfo is None:
                    target = target.replace(
                        tzinfo=timezone.utc
                    )

                return max(
                    0.0,
                    (
                        target - datetime.now(timezone.utc)
                    ).total_seconds(),
                )
            except (TypeError, ValueError):
                pass

    try:
        details = response.json().get(
            "error", {}
        ).get("details", [])

        for detail in details:
            delay = detail.get("retryDelay", "")

            if re.fullmatch(r"\d+(?:\.\d+)?s", delay):
                return float(delay[:-1])
    except (AttributeError, ValueError, TypeError):
        pass

    return 0.0


class BatchAdvisoryV4:

    def __init__(
        self,
        llm,
        batch_size=5,
        rpm=6,
        refresh_cache=False,
    ):
        if not 1 <= batch_size <= 10:
            raise ValueError("Invalid batch size")

        if not 1 <= rpm <= 60:
            raise ValueError("Invalid RPM")

        self.llm = llm
        self.batch_size = batch_size
        self.interval = 60.0 / rpm
        self.next_request = 0.0
        self.refresh_cache = refresh_cache
        self.cache_hits = 0
        self.blocked = False

        self.client = httpx.Client(
            timeout=llm.timeout
        )

        root = (
            Path.home()
            / ".cache"
            / "medharmoniq"
            / "correction_advisory_v4"
        )

        root.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700,
        )

        path = root / "advisory.sqlite3"

        fd = os.open(
            path,
            os.O_CREAT | os.O_RDWR,
            0o600,
        )
        os.close(fd)

        self.db = sqlite3.connect(path)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS advisory_cache (
                cache_key TEXT PRIMARY KEY,
                explanation TEXT NOT NULL
            )
        """)

        self.db.commit()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.client.close()
        self.db.close()

    def cache_key(self, metadata):

        payload = {
            "version": PROMPT_VERSION,
            "backend": self.llm.name,
            "endpoint": self.llm.base_url,
            "metadata": metadata,
        }

        return hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

    def cached(self, key):

        if self.refresh_cache:
            return None

        row = self.db.execute(
            """
            SELECT explanation
            FROM advisory_cache
            WHERE cache_key=?
            """,
            (key,),
        ).fetchone()

        if row and valid_text(row[0]):
            self.cache_hits += 1
            return row[0]

        return None

    def remember(self, key, explanation):

        self.db.execute(
            """
            INSERT OR REPLACE INTO advisory_cache
            VALUES (?, ?)
            """,
            (key, explanation),
        )

        self.db.commit()

    def throttle(self):

        delay = self.next_request - time.monotonic()

        if delay > 0:
            time.sleep(delay)

        self.next_request = (
            time.monotonic() + self.interval
        )

    def request(self, prompt, count):

        for attempt in range(3):

            self.throttle()

            started = time.perf_counter()
            response = None

            try:
                if self.llm.backend == "google_ai_studio":

                    url = (
                        "https://generativelanguage.googleapis.com"
                        f"/v1beta/models/{self.llm.model}"
                        ":generateContent"
                    )

                    response = self.client.post(
                        url,
                        headers={
                            "x-goog-api-key":
                                self.llm.api_key,
                        },
                        json={
                            "contents": [{
                                "parts": [{
                                    "text": prompt,
                                }]
                            }],
                            "generationConfig": {
                                "temperature": 0.0,
                                "maxOutputTokens": 4096,
                                "responseMimeType":
                                    "application/json",
                            },
                        },
                    )

                elif self.llm.backend == "openai_compatible":

                    base = self.llm.base_url

                    url = (
                        base
                        if base.endswith("/chat/completions")
                        else base + "/chat/completions"
                    )

                    response = self.client.post(
                        url,
                        headers={
                            "Authorization":
                                f"Bearer {self.llm.api_key}"
                        } if self.llm.api_key else {},
                        json={
                            "model": self.llm.model,
                            "temperature": 0.0,
                            "max_tokens": 2048,
                            "messages": [{
                                "role": "user",
                                "content": prompt,
                            }],
                        },
                    )

                else:
                    return None, "UNSUPPORTED_BACKEND"

            except httpx.TransportError as exc:

                self.llm.request_metrics.append({
                    "backend": self.llm.name,
                    "attempt": attempt + 1,
                    "batch_size": count,
                    "status_code": None,
                    "error_type": type(exc).__name__,
                    "latency_ms": round(
                        (time.perf_counter() - started)
                        * 1000, 3
                    ),
                })

                if attempt == 2:
                    return None, "TRANSPORT_ERROR"

                time.sleep(
                    min(30, 2 ** (attempt + 1))
                    + random.uniform(0, 1)
                )

                continue

            code = response.status_code

            try:
                data = response.json()
            except ValueError:
                data = {}

            if not isinstance(data, dict):
                data = {}

            google = (
                self.llm.backend == "google_ai_studio"
            )

            usage = data.get(
                "usageMetadata" if google else "usage",
                {},
            ) or {}

            if not isinstance(usage, dict):
                usage = {}

            self.llm.request_metrics.append({
                "backend": self.llm.name,
                "attempt": attempt + 1,
                "batch_size": count,
                "status_code": code,
                "latency_ms": round(
                    (time.perf_counter() - started)
                    * 1000, 3
                ),
                "input_tokens": usage.get(
                    "promptTokenCount"
                    if google else "prompt_tokens"
                ),
                "output_tokens": usage.get(
                    "candidatesTokenCount"
                    if google else "completion_tokens"
                ),
                "total_tokens": usage.get(
                    "totalTokenCount"
                    if google else "total_tokens"
                ),
            })

            if 200 <= code < 300:

                try:
                    if google:
                        parts = data["candidates"][0][
                            "content"
                        ]["parts"]

                        raw = "".join(
                            p.get("text", "")
                            for p in parts
                            if not p.get("thought")
                        )

                    else:
                        raw = data["choices"][0][
                            "message"
                        ]["content"]

                    if not isinstance(raw, str) or not raw:
                        return None, "EMPTY_RESPONSE"

                    return raw, None

                except (KeyError, IndexError, TypeError):
                    return None, "INVALID_RESPONSE"

            retryable = (
                code in (408, 429)
                or 500 <= code <= 599
            )

            if not retryable or attempt == 2:
                return None, f"HTTP_{code}"

            delay = max(
                retry_after(response),
                2 ** (attempt + 1)
                + random.uniform(0, 1),
            )

            # Do not retry earlier than the provider permits.
            if delay > 60:
                return None, f"HTTP_{code}"

            time.sleep(delay)

        return None, "RETRY_EXHAUSTED"

    def batch(self, metadata):

        if self.blocked:
            return {}, "API_BLOCKED"

        items = [
            {
                "key": f"item_{i}",
                **value,
            }
            for i, value in enumerate(metadata)
        ]

        prompt = (
            PROMPT
            + "\nINPUT:\n"
            + json.dumps(
                items,
                ensure_ascii=False,
            )
        )

        raw, error = self.request(
            prompt,
            len(items),
        )

        if error:

            # Avoid repeatedly calling an exhausted
            # quota or invalid API credential.
            if error in (
                "HTTP_429",
                "HTTP_401",
                "HTTP_403",
            ):
                self.blocked = True

            return {}, error

        try:
            results = parse_batch(
                raw,
                {item["key"] for item in items},
            )

            return results, None

        except (ValueError, TypeError):
            return {}, "INVALID_JSON"

    def run(self, metadata_list):

        results = [None] * len(metadata_list)
        pending = []

        for i, metadata in enumerate(metadata_list):

            key = self.cache_key(metadata)
            cached = self.cached(key)

            if cached is not None:
                results[i] = {
                    "status": "SUCCESS",
                    "explanation": cached,
                    "backend": self.llm.name,
                    "cache_hit": True,
                }
            else:
                pending.append((i, metadata, key))

        for start in range(
            0, len(pending), self.batch_size
        ):
            chunk = pending[
                start:start + self.batch_size
            ]

            values, error = self.batch(
                [item[1] for item in chunk]
            )

            for j, (i, metadata, key) in enumerate(chunk):

                explanation = values.get(f"item_{j}")
                item_error = error

                # Recover incomplete or invalid output
                # without re-requesting successful items.
                if not explanation and error in (
                    None,
                    "INVALID_JSON",
                    "EMPTY_RESPONSE",
                    "INVALID_RESPONSE",
                ):
                    single, item_error = self.batch(
                        [metadata]
                    )
                    explanation = single.get("item_0")

                if valid_text(explanation):

                    self.remember(key, explanation)

                    results[i] = {
                        "status": "SUCCESS",
                        "explanation": explanation,
                        "backend": self.llm.name,
                        "cache_hit": False,
                    }

                else:

                    results[i] = {
                        "status": "FALLBACK",
                        "error_type": (
                            item_error
                            or "MISSING_ADVICE"
                        ),
                        "cache_hit": False,
                    }

        return results
