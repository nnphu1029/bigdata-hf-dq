from lakehouse.partial_execution import resolve_batch


PERSON = {
    "person_source_value",
    "gender",
    "year_of_birth",
}

MEASUREMENT = {
    "person_source_value",
    "source_record_id",
    "event_date",
    "meas_lvef",
}

DRUG = {
    "person_source_value",
    "source_record_id",
    "drug_code",
    "drug_start_date",
}


def dataset(slots, tables, blockers=(), dataset_id="file-0000"):
    return {
        "dataset_id": dataset_id,
        "columns": {slot: slot for slot in slots},
        "tables": list(tables),
        "blockers": list(blockers),
    }


def test_complete_person():
    result = resolve_batch([
        dataset(PERSON, ["person"])
    ])

    assert result["status"] == "READY"
    assert result["tables"] == ["person"]
    assert not result["issues"]


def test_partial_same_dataset():
    result = resolve_batch([
        dataset(
            PERSON | {"meas_lvef"},
            ["person"],
            ["measurement: missing event_date, source_record_id"],
        )
    ])

    assert result["status"] == "PARTIAL_READY"
    assert result["tables"] == ["person"]

    plan = result["datasets"][0]
    assert plan["table_plans"]["measurement"]["status"] == "BLOCKED"


def test_partial_multiple_datasets():
    result = resolve_batch([
        dataset(PERSON, ["person"]),
        dataset(
            {"person_source_value", "meas_lvef"},
            [],
            ["measurement: missing event_date, source_record_id"],
            "file-0001",
        ),
    ])

    assert result["status"] == "PARTIAL_READY"
    assert result["tables"] == ["person"]


def test_no_person_dependency():
    result = resolve_batch([
        dataset(MEASUREMENT, ["measurement"])
    ])

    assert result["status"] == "BLOCKED"
    assert not result["tables"]

    assert any(
        issue["reason_code"] == "PERSON_DEPENDENCY_UNAVAILABLE"
        for issue in result["issues"]
    )


def test_complete_multiple_datasets():
    result = resolve_batch([
        dataset(PERSON, ["person"]),
        dataset(MEASUREMENT, ["measurement"], dataset_id="file-0001"),
    ])

    assert result["status"] == "READY"
    assert result["tables"] == ["measurement", "person"]


def test_missing_drug_duration():
    result = resolve_batch([
        dataset(
            PERSON | DRUG,
            ["person", "drug_exposure"],
            ["drug_exposure: missing end date or days supply"],
        )
    ])

    assert result["status"] == "PARTIAL_READY"
    assert result["tables"] == ["person"]

    assert any(
        issue["reason_code"] == "MISSING_DRUG_DURATION"
        for issue in result["issues"]
    )


def test_unknown_error_fails_closed():
    result = resolve_batch([
        dataset(
            PERSON,
            ["person"],
            ["Unknown compiler error"],
        )
    ])

    assert result["status"] == "BLOCKED"
    assert not result["tables"]


def test_no_target_table():
    result = resolve_batch([
        dataset({"person_source_value"}, [])
    ])

    assert result["status"] == "BLOCKED"
    assert not result["tables"]
    assert result["issues"][0]["reason_code"] == "NO_TARGET_TABLE"


def test_missing_slot_feedback():
    result = resolve_batch([
        dataset(
            PERSON | {"meas_lvef"},
            ["person"],
            ["measurement: missing event_date, source_record_id"],
        )
    ])

    issue = result["issues"][0]

    assert issue["reason_code"] == "MISSING_REQUIRED_SLOTS"
    assert issue["fields"] == ["event_date", "source_record_id"]
    assert issue["responsible_party"] == "SOURCE_OR_MAPPING_REVIEW"
    assert issue["recommended_action"] == (
        "VERIFY_MAPPING_OR_REQUEST_SOURCE_DATA"
    )


def test_blocked_table_not_executable():
    result = resolve_batch([
        dataset(
            PERSON | DRUG,
            ["person", "drug_exposure"],
            ["drug_exposure: missing end date or days supply"],
        )
    ])

    for plan in result["datasets"]:
        for table in plan["tables"]:
            assert plan["table_plans"][table]["status"] == "READY"
