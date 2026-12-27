"""Resolve safe table-level execution and remediation metadata."""

from agent.harmonizer.catalog import MEASUREMENT_SLOT_META


TABLE_REQUIREMENTS = {
    "person": {
        "person_source_value",
        "gender",
        "year_of_birth",
    },
    "condition_occurrence": {
        "person_source_value",
        "source_record_id",
        "event_date",
    },
    "measurement": {
        "person_source_value",
        "source_record_id",
        "event_date",
    },
    "drug_exposure": {
        "person_source_value",
        "source_record_id",
        "drug_start_date",
    },
}

TABLE_TRIGGERS = {
    "person": {
        "gender", "year_of_birth", "birth_date", "care_site",
    },
    "condition_occurrence": {
        "condition_code", "condition_concept_id",
        "condition_end_date",
    },
    "measurement": set(MEASUREMENT_SLOT_META) | {
        "meas_lvef_range_low",
        "meas_lvef_range_high",
        "meas_creatinine_unit_col",
    },
    "drug_exposure": {
        "drug_code", "drug_start_date", "drug_end_date",
        "drug_days_supply", "drug_quantity", "drug_refills",
    },
}


def make_issue(
    dataset_id,
    table,
    reason_code,
    message,
    fields=(),
    responsible_party="MAPPING_REVIEW",
    recommended_action="REVIEW_MAPPING",
):
    return {
        "dataset_id": dataset_id,
        "table": table,
        "reason_code": reason_code,
        "message": message,
        "fields": sorted(set(fields)),
        "responsible_party": responsible_party,
        "recommended_action": recommended_action,
    }


def resolve_dataset(plan):
    names = set(plan["columns"])
    dataset_id = plan["dataset_id"]

    issues = []
    table_plans = {}
    recognized = set()

    for table, triggers in TABLE_TRIGGERS.items():
        if not names & triggers:
            continue

        missing = TABLE_REQUIREMENTS[table] - names
        table_issues = []

        if missing:
            message = (
                f"{table}: missing "
                + ", ".join(sorted(missing))
            )

            recognized.add(message)

            table_issues.append(make_issue(
                dataset_id,
                table,
                "MISSING_REQUIRED_SLOTS",
                message,
                missing,
                "SOURCE_OR_MAPPING_REVIEW",
                "VERIFY_MAPPING_OR_REQUEST_SOURCE_DATA",
            ))

        if table == "drug_exposure":
            if not names & {
                "drug_end_date", "drug_days_supply"
            }:
                message = (
                    "drug_exposure: missing end date "
                    "or days supply"
                )

                recognized.add(message)

                table_issues.append(make_issue(
                    dataset_id,
                    table,
                    "MISSING_DRUG_DURATION",
                    message,
                    {"drug_end_date", "drug_days_supply"},
                    "SOURCE_OR_MAPPING_REVIEW",
                    "VERIFY_MAPPING_OR_REQUEST_SOURCE_DATA",
                ))

        if table not in plan["tables"] and not table_issues:
            table_issues.append(make_issue(
                dataset_id,
                table,
                "UNSUPPORTED_TABLE_MAPPING",
                "Table has no executable mapping",
            ))

        table_plans[table] = {
            "status": "BLOCKED" if table_issues else "READY",
            "issues": table_issues,
        }

        issues.extend(table_issues)

    # Unknown or unsupported compiler errors remain
    # dataset-level blockers until explicitly classified.
    unresolved = [
        message
        for message in plan["blockers"]
        if message not in recognized
    ]

    for message in unresolved:
        issues.append(make_issue(
            dataset_id,
            None,
            "UNRESOLVED_COMPILER_ERROR",
            message,
            responsible_party="SYSTEM_OR_MAPPING_REVIEW",
            recommended_action="REVIEW_COMPILER_ERROR",
        ))

    if unresolved:
        for table_plan in table_plans.values():
            table_plan["status"] = "BLOCKED"

    if not table_plans:
        issues.append(make_issue(
            dataset_id,
            None,
            "NO_TARGET_TABLE",
            "Dataset has no executable OMOP target",
            responsible_party="MAPPING_REVIEW",
            recommended_action="REVIEW_DATASET_PURPOSE",
        ))

    plan["table_plans"] = table_plans
    plan["issues"] = issues

    refresh_dataset(plan)

    return plan


def refresh_dataset(plan):
    plan["tables"] = sorted(
        table
        for table, detail in plan["table_plans"].items()
        if detail["status"] == "READY"
    )

    if not plan["tables"]:
        plan["status"] = "BLOCKED"
    elif plan["issues"]:
        plan["status"] = "PARTIAL_READY"
    else:
        plan["status"] = "READY"

    plan["blockers"] = [
        issue["message"] for issue in plan["issues"]
    ]


def resolve_batch(plans):
    plans = [resolve_dataset(plan) for plan in plans]

    has_person = any(
        "person" in plan["tables"]
        for plan in plans
    )

    if not has_person:
        for plan in plans:
            for table in list(plan["tables"]):
                issue = make_issue(
                    plan["dataset_id"],
                    table,
                    "PERSON_DEPENDENCY_UNAVAILABLE",
                    "Batch has no executable person dataset",
                    {"person_source_value"},
                    "SOURCE_OR_MAPPING_REVIEW",
                    "PROVIDE_VALID_PERSON_DATASET",
                )

                detail = plan["table_plans"][table]
                detail["status"] = "BLOCKED"
                detail["issues"].append(issue)
                plan["issues"].append(issue)

            refresh_dataset(plan)

    tables = sorted({
        table
        for plan in plans
        for table in plan["tables"]
    })

    issues = [
        issue
        for plan in plans
        for issue in plan["issues"]
    ]

    status = (
        "BLOCKED" if not tables
        else "PARTIAL_READY" if issues
        else "READY"
    )

    return {
        "status": status,
        "tables": tables,
        "issues": issues,
        "blockers": [
            f"{issue['dataset_id']}: {issue['message']}"
            for issue in issues
        ],
        "datasets": plans,
    }
