"""Verified input boundary for Gold Publication V4."""

from copy import deepcopy

TABLES = (
    "person",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_contract(contract):

    require(
        set(contract["tables"]) == set(TABLES),
        "Gold requires all four OMOP tables",
    )

    require(
        all(
            type(n) is int and n >= 0
            for n in contract["tables"].values()
        ),
        "Invalid Silver table counts",
    )

    for table in TABLES:
        for name in (table, f"_{table}_lineage"):
            require(
                name in contract["silver_artifacts"],
                f"Missing Gold artifact: {name}",
            )

    require(
        "issues_detail" in contract["dq_artifacts"],
        "Missing DQ findings",
    )

    return deepcopy(contract)


def resolve_gold_input(s3, **identity):

    from lakehouse.correction_reader_v4 import (
        CorrectionReader,
    )

    reader = CorrectionReader(
        s3,
        **identity,
    )

    return validate_contract(reader.contract)
