"""Shared correction capabilities and DQ thresholds."""

from datetime import date

UPDATE_RULES = {'CONDITION_DATE_ORDER': ('condition_occurrence',
                          'condition_start_date',
                          'condition_end_date'),
 'DRUG_DATE_ORDER': ('drug_exposure',
                     'drug_exposure_start_date',
                     'drug_exposure_end_date')}

DELETE_RULES = {'CONDITION_DUPLICATE_CANDIDATE': 'condition_occurrence',
 'DRUG_DUPLICATE_CANDIDATE': 'drug_exposure',
 'MEASUREMENT_DUPLICATE_CANDIDATE': 'measurement'}

DRUG_DURATION_TOLERANCE_DAYS = 1


def drug_duration_mismatch(
    start: date | None,
    end: date | None,
    days_supply: int | None,
) -> bool:
    """Evaluate the same duration condition as the DQ rule."""
    if start is None or end is None or days_supply is None:
        return False

    if end < start:
        return False

    interval = (end - start).days + 1

    return (
        abs(days_supply - interval)
        > DRUG_DURATION_TOLERANCE_DAYS
    )
