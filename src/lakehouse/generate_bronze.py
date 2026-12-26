import os
import re
import json
import argparse
import hashlib
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.config import Config
from generator.single_source import build_single_source_dataset
from generator.generate import ERROR_RATES


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--batch-id", default=None)
    parser.add_argument("--n", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--preset", default="vn_hospital")

    parser.add_argument("--rates", default=None)
    args = parser.parse_args()
    rates = json.loads(args.rates) if args.rates else None
    if rates is not None and (not isinstance(rates, dict) or set(rates) - set(ERROR_RATES) or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in rates.values())):
        parser.error("Invalid error rates")

    batch_id = args.batch_id or uuid4().hex

    if not re.fullmatch(r"[a-f0-9]{32}", batch_id):
        raise ValueError("Invalid batch ID")

    if args.n <= 0:
        raise ValueError("Invalid record count")

    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.preset):
        raise ValueError("Invalid source preset")

    result = build_single_source_dataset(
        n=args.n,
        seed=args.seed,
        preset=args.preset,
        rates=rates,
        on_progress=print
    )

    output = Path("data/lakehouse") / batch_id
    output.mkdir(parents=True, exist_ok=False)

    raw_file = output / "patients.csv"
    truth_file = output / "ground_truth.csv"

    result["df"].to_csv(raw_file, index=False)
    result["truth"].to_csv(truth_file, index=False)

    (output / "ground_truth_mapping.json").write_text(
        json.dumps(
            result["ground_truth_mapping"],
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    object_key = (
        f"raw/source={args.preset}/"
        f"batch_id={batch_id}/patients.csv"
    )

    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT_URL"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"}
        )
    )

    existing = s3.list_objects_v2(
        Bucket="bronze",
        Prefix=f"raw/source={args.preset}/batch_id={batch_id}/",
        MaxKeys=1
    )

    if existing.get("Contents"):
        raise RuntimeError("Bronze batch already exists")

    with raw_file.open("rb") as stream:
        checksum = hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()

    s3.upload_file(
        str(raw_file),
        "bronze",
        object_key,
        ExtraArgs={"ContentType": "text/csv"}
    )

    manifest = {
        "batch_id": batch_id,
        "preset": args.preset,
        "seed": args.seed,
        "rates": rates if rates is not None else ERROR_RATES,
        "requested_records": args.n,
        "actual_records": len(result["df"]),
        "injected_errors": len(result["truth"]),
        "duplicate_records": len(result["dup"]),
        "sha256": checksum,
        "bronze_path": f"s3a://bronze/{object_key}"
    }

    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8"
    )

    manifest_key = (
        f"raw/source={args.preset}/"
        f"batch_id={batch_id}/manifest.json"
    )

    s3.put_object(
        Bucket="bronze",
        Key=manifest_key,
        Body=json.dumps(
            manifest, indent=2
        ).encode("utf-8"),
        ContentType="application/json"
    )

    print("MANIFEST:", f"s3a://bronze/{manifest_key}")
    print(json.dumps(manifest, indent=2))
    print("BRONZE INGESTION: SUCCESS")


if __name__ == "__main__":
    main()
