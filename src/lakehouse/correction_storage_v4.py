"""Group-scoped storage adapter for existing Correction Agent."""

import copy
import json
import re

from agent.correction.models import PK, column_type
from hf_omop_demo.schema_spec import SCHEMA_SPEC


MAX_GROUP_ROWS = 10000
MAX_GROUP_BYTES = 64 * 1024 * 1024


def list_json_objects(s3, prefix):
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket="silver", Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith(".json"):
                yield obj


def index_group_objects(s3, root, limit=50000):
    """Bound object metadata, never materialize cross-group evidence rows."""
    result = {}
    for i, obj in enumerate(list_json_objects(s3, root), 1):
        if i > limit:
            return None  # Fall back to the original group-scoped listing.
        part, sep, _ = obj["Key"][len(root):].partition("/")
        if sep and re.fullmatch(r"group_id=[a-f0-9]{32}", part):
            result.setdefault(root + part + "/", []).append(obj)
    return result


def group_objects(index, prefix):
    if index is None or not re.search(r"/group_id=[a-f0-9]{32}/$", prefix):
        return None
    return index.get(prefix, [])


def read_json_rows(
    s3,
    prefix,
    max_rows=MAX_GROUP_ROWS,
    max_bytes=MAX_GROUP_BYTES,
    *,
    objects=None,
):

    rows = []
    total_bytes = 0

    if objects is None:
        objects = list_json_objects(s3, prefix)

    for obj in objects:
        key = obj["Key"]
        if not key.startswith(prefix) or not key.endswith(".json"):
            raise RuntimeError("Invalid correction group object")
        total_bytes += obj["Size"]
        if total_bytes > max_bytes:
            raise RuntimeError("Correction group byte limit exceeded")

        body = s3.get_object(Bucket="silver", Key=key)["Body"]
        try:
            for line in body.iter_lines():
                if not line:
                    continue
                if len(rows) >= max_rows:
                    raise RuntimeError("Correction group row limit exceeded")
                rows.append(json.loads(line))
        finally:
            body.close()

    return rows


class CorrectionStorageV4:

    def __init__(
        self,
        s3,
        manifest,
        group_id,
        table,
        expected_ids,
        *,
        object_index=None,
    ):

        if not re.fullmatch(r"[a-f0-9]{32}", group_id):
            raise ValueError("Invalid group ID")

        if table not in PK:
            raise ValueError("Unknown OMOP table")

        self.table = table
        self.rows = {}
        self.text_rows = {}

        contract = manifest["contract"]

        self.version = contract[
            "silver_artifacts"
        ][table]["version"]

        prefix = (
            manifest["output_prefix"]
            + f"/snapshots/group_id={group_id}/"
        )

        snapshots = read_json_rows(
            s3, prefix, objects=group_objects(object_index, prefix)
        )

        schema = set(SCHEMA_SPEC[table]["columns"])

        for item in snapshots:

            if item["table_name"] != table:
                raise ValueError("Snapshot table mismatch")

            if item["delta_version"] != self.version:
                raise ValueError("Snapshot version mismatch")

            rid = int(item["record_id"])

            if rid <= 0 or rid in self.rows:
                raise ValueError("Invalid snapshot identity")

            snapshot = json.loads(item["snapshot_json"])
            text_row = json.loads(item["text_values_json"])

            if set(snapshot) != schema or set(text_row) != schema:
                raise ValueError("Incomplete OMOP snapshot")

            if snapshot[PK[table]] != rid:
                raise ValueError("Snapshot primary key mismatch")

            self.rows[rid] = snapshot
            self.text_rows[rid] = text_row

        if set(self.rows) != set(expected_ids):
            raise ValueError("Snapshot coverage mismatch")

    def read_rows(self, table, ids, columns):

        if table != self.table:
            raise ValueError("Cross-table read rejected")

        for column in columns:
            column_type(table, column)

        return {
            rid: {
                col: self.text_rows[rid][col]
                for col in columns
            }
            for rid in ids
            if rid in self.text_rows
        }

    def read_snapshots(self, table, ids):

        if table != self.table:
            raise ValueError("Cross-table read rejected")

        return {
            rid: copy.deepcopy(self.rows[rid])
            for rid in ids
            if rid in self.rows
        }
