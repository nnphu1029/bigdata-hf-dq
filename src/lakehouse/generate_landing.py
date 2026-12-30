import re
import json
import argparse
from pathlib import Path
from uuid import uuid4

from generator.single_source import build_single_source_dataset
from generator.generate import ERROR_RATES
from lakehouse import landing
from lakehouse.batch_lock import batch_lock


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

    with batch_lock(args.preset, batch_id):
        generate(args, batch_id, rates)


def generate(args, batch_id, rates):
    output = Path("data/lakehouse") / batch_id
    s3 = landing.get_s3_client()

    if landing.batch_ready(s3, args.preset, batch_id):
        manifest = landing.read_manifest(s3, args.preset, batch_id)
        expected = {
            "seed": args.seed,
            "rates": rates if rates is not None else ERROR_RATES,
            "requested_records": args.n,
        }

        if manifest.get("generator") != expected:
            raise RuntimeError("Generator configuration mismatch")

        local_manifest = output / "manifest.json"
        if not local_manifest.is_file():
            raise RuntimeError("Missing local generation evidence")

        if json.loads(local_manifest.read_text()) != manifest:
            raise RuntimeError("Local manifest mismatch")

        for name in ("ground_truth.csv", "ground_truth_mapping.json",
                     "evaluation_metadata.json"):
            if not (output / name).is_file():
                raise RuntimeError(f"Missing evidence: {name}")

        print("PASS LANDING_CHECKPOINT_REUSED", flush=True)
        return

    if output.exists() or landing.batch_exists(s3, args.preset, batch_id):
        raise RuntimeError("Incomplete Landing requires reconciliation")

    result = build_single_source_dataset(
        n=args.n,
        seed=args.seed,
        preset=args.preset,
        rates=rates,
        on_progress=print,
        retain_intermediates=False
    )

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

    file_metadata = landing.upload_part(
        s3,
        args.preset,
        batch_id,
        raw_file,
        "part-00000.csv",
        len(result["df"])
    )

    manifest = landing.build_manifest(
        args.preset,
        batch_id,
        [file_metadata]
    )

    manifest["generator"] = {
        "seed": args.seed,
        "rates": rates if rates is not None else ERROR_RATES,
        "requested_records": args.n
    }

    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8"
    )

    evaluation_metadata = {
        "batch_id": batch_id,
        "injected_errors": len(result["truth"]),
        "duplicate_records": result["duplicate_count"]
    }

    (output / "evaluation_metadata.json").write_text(
        json.dumps(evaluation_metadata, indent=2),
        encoding="utf-8"
    )

    landing.complete_batch(s3, manifest)

    print("BATCH ID:", batch_id)
    print("LANDING PATH:",
          "s3a://bronze/" +
          landing.batch_prefix(args.preset, batch_id))
    print(json.dumps(manifest, indent=2))
    print("DATA GENERATION: SUCCESS")


if __name__ == "__main__":
    main()
