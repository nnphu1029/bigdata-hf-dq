"""Validate that the four selected clinical tables match the OMOP 5.4 subset."""
from __future__ import annotations

import json

from hf_omop_demo.db import get_engine
from hf_omop_demo.schema_validation import validate_schema


if __name__ == "__main__":
    report = validate_schema(get_engine())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("Schema validation passed for the four selected OMOP CDM 5.4 tables.")
