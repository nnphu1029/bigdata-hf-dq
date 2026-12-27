"""Compile verified multi-dataset approvals into execution plans."""

import argparse
import json

from agent.harmonizer.catalog import (
    MEASUREMENT_SLOT_META,
    normalize_ascii_unit,
    DATE_FORMAT_CHOICES,
    GENDER_MAP_PRESETS,
)

from lakehouse import bronze_reader

from lakehouse.approval_reader import read_published_approval

from lakehouse.approval_verification import (
    verify_batch_approvals,
    bronze_identity,
)

from lakehouse.hashing import canonical_sha256
from lakehouse.partial_execution import resolve_batch


PERSON = {
    "gender",
    "year_of_birth",
}

CONDITION = {
    "condition_code",
    "condition_concept_id",
}

DRUG = {
    "drug_code",
}

DATES = {
    "event_date",
    "condition_end_date",
    "drug_start_date",
    "drug_end_date",
}

SUPPORTED = (
    PERSON
    | CONDITION
    | DRUG
    | DATES
    | set(MEASUREMENT_SLOT_META)
    | {
        "person_source_value",
        "source_record_id",
        "meas_lvef_range_low",
        "meas_lvef_range_high",
        "meas_creatinine_unit_col",
        "drug_days_supply",
    }
)


def compile_dataset(approval, dataset):

    mappings = [
        m for m in approval.mapping_spec.mappings
        if m.semantic_slot != "unmapped_ignore"
    ]

    slots = {
        m.semantic_slot: m for m in mappings
    }

    names = set(slots)
    blockers = []
    tables = []
    measurements = []
    dates = {}

    if len(slots) != len(mappings):
        raise ValueError("Duplicate semantic slots")

    if approval.bronze != bronze_identity(dataset):
        raise ValueError("Bronze identity mismatch")

    unsupported = names - SUPPORTED

    if unsupported:
        blockers.append(
            "Unsupported slots: "
            + ", ".join(sorted(unsupported))
        )

    def require(table, required):
        missing = required - names

        if missing:
            blockers.append(
                f"{table}: missing "
                + ", ".join(sorted(missing))
            )
        else:
            tables.append(table)

    if names & PERSON:
        require(
            "person",
            PERSON | {"person_source_value"},
        )

    if names & CONDITION:
        require(
            "condition_occurrence",
            {
                "person_source_value",
                "source_record_id",
                "event_date",
            },
        )

    measurement_slots = (
        names & set(MEASUREMENT_SLOT_META)
    )

    if measurement_slots:
        require(
            "measurement",
            {
                "person_source_value",
                "source_record_id",
                "event_date",
            },
        )

    if names & DRUG:
        require(
            "drug_exposure",
            {
                "person_source_value",
                "source_record_id",
                "drug_start_date",
            },
        )

        if not (
            {"drug_end_date", "drug_days_supply"}
            & names
        ):
            blockers.append(
                "drug_exposure: missing end date "
                "or days supply"
            )

    dependencies = {
        "condition_end_date": CONDITION,
        "meas_lvef_range_low": {"meas_lvef"},
        "meas_lvef_range_high": {"meas_lvef"},
        "meas_creatinine_unit_col": {
            "meas_creatinine"
        },
        "drug_start_date": DRUG,
        "drug_end_date": DRUG,
        "drug_days_supply": DRUG,
    }

    for slot, parents in dependencies.items():
        if slot in names and not names & parents:
            blockers.append(
                f"Orphan semantic slot: {slot}"
            )

    for index, (slot, meta) in enumerate(
        MEASUREMENT_SLOT_META.items(),
        start=1,
    ):
        if slot not in slots:
            continue

        unit = (
            normalize_ascii_unit(slots[slot].unit)
            or meta["default_unit"]
        )

        if unit not in meta["allowed_units"]:
            blockers.append(
                f"Unsupported measurement unit: {slot}"
            )

        measurements.append({
            "index": index,
            "slot": slot,
            "label": meta["label"],
            "unit": unit,
            **{
                key: (
                    meta.get(key)
                    if meta.get(key) in names
                    else None
                )
                for key in (
                    "range_low_slot",
                    "range_high_slot",
                    "unit_col_slot",
                )
            },
        })

    for slot in sorted(names & DATES):
        fmt = slots[slot].date_format or "AUTO"

        if fmt not in (*DATE_FORMAT_CHOICES, "AUTO"):
            blockers.append(
                f"Unsupported date format: {slot}"
            )

        dates[slot] = fmt

    gender = None

    if "gender" in slots:
        gender = slots["gender"].gender_map or "AUTO"

        if gender not in GENDER_MAP_PRESETS:
            blockers.append("Unsupported gender map")

    status = (
        "BLOCKED" if blockers
        else "READY" if tables
        else "NO_TARGET_TABLE"
    )

    return {
        "dataset_id": approval.dataset_id,
        "approved_mapping_sha256":
            approval.approved_mapping_sha256,
        "source": {
            **approval.bronze.model_dump(mode="json"),
            "format": dataset["format"],
        },
        "columns": {
            slot: m.source_column
            for slot, m in sorted(slots.items())
        },
        "ignored_columns": sorted(
            m.source_column
            for m in approval.mapping_spec.mappings
            if m.semantic_slot == "unmapped_ignore"
        ),
        "tables": tables,
        "date_formats": dates,
        "gender_map": gender,
        "measurements": measurements,
        "status": status,
        "blockers": blockers,
    }


def compile_batch(s3, source, batch_id, approval_id):

    publication = read_published_approval(
        s3, source, batch_id, approval_id
    )

    approvals = publication["approvals"]

    verified = verify_batch_approvals(
        s3, approvals
    )

    manifest = bronze_reader.load_batch(
        s3, source, batch_id
    )

    if canonical_sha256(manifest) != (
        verified["manifest_sha256"]
    ):
        raise ValueError("Manifest changed after verification")

    datasets = {
        d["dataset_id"]: d
        for d in bronze_reader.list_datasets(manifest)
    }

    plans = [
        compile_dataset(
            approval,
            datasets[approval.dataset_id],
        )
        for approval in sorted(
            approvals,
            key=lambda item: item.dataset_id,
        )
    ]

    execution = resolve_batch(plans)

    plan = {
        "format_version": 4,
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "batch_proposal_id":
            verified["batch_proposal_id"],
        "manifest_sha256":
            verified["manifest_sha256"],
        "dataset_count": len(plans),
        "total_rows": verified["total_rows"],
        "execution_mode": "STAGING_ONLY",
        **execution,
    }

    plan["plan_sha256"] = canonical_sha256(plan)

    return plan


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--approval-id", required=True)

    args = parser.parse_args()

    s3 = bronze_reader.get_s3_client()

    try:
        plan = compile_batch(
            s3,
            args.source,
            args.batch_id,
            args.approval_id,
        )
    finally:
        s3.close()

    print(json.dumps(
        plan,
        ensure_ascii=False,
        indent=2,
    ))

    return 0 if plan["status"] == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
