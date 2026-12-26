from datetime import date, datetime, time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from openpyxl import load_workbook


DEFAULT_BATCH_ROWS = 25_000
MAX_BATCH_CELLS = 500_000


def normalize_value(value):
    if value is None:
        return None

    if isinstance(value, (datetime, date, time)):
        return value.isoformat()

    if isinstance(value, bool):
        return "true" if value else "false"

    return str(value)


def validate_headers(row):
    headers = [
        str(value).strip() if value is not None else ""
        for value in row
    ]

    if not headers or any(not name for name in headers):
        raise ValueError("Empty Excel column name")

    if len(set(name.casefold() for name in headers)) != len(headers):
        raise ValueError("Duplicate Excel column names")

    return headers


def convert_sheet(
    sheet,
    output_path,
    batch_rows=DEFAULT_BATCH_ROWS
):
    rows = sheet.iter_rows(values_only=True)

    header = next(rows, None)

    if header is None:
        return None

    if all(value is None for value in header):
        raise ValueError(
            f"Missing header in sheet: {sheet.title}"
        )

    columns = validate_headers(header)

    schema = pa.schema([
        pa.field(name, pa.string())
        for name in columns
    ])

    effective_batch_rows = min(
        batch_rows,
        max(1, MAX_BATCH_CELLS // len(columns))
    )

    buffers = [[] for _ in columns]

    records = 0
    skipped_empty_rows = 0

    def flush(writer):
        if not buffers[0]:
            return

        arrays = [
            pa.array(buffer, type=pa.string())
            for buffer in buffers
        ]

        table = pa.Table.from_arrays(
            arrays,
            schema=schema
        )

        writer.write_table(table)

        for buffer in buffers:
            buffer.clear()

    with pq.ParquetWriter(
        str(output_path),
        schema,
        compression="snappy",
        use_dictionary=True
    ) as writer:

        for row in rows:
            if all(value is None for value in row):
                skipped_empty_rows += 1
                continue

            if len(row) != len(columns):
                raise ValueError(
                    f"Invalid row width in sheet: "
                    f"{sheet.title}"
                )

            for index, value in enumerate(row):
                buffers[index].append(
                    normalize_value(value)
                )

            records += 1

            if len(buffers[0]) >= effective_batch_rows:
                flush(writer)

        flush(writer)

    return {
        "sheet": sheet.title,
        "path": str(output_path),
        "records": records,
        "columns": columns,
        "column_count": len(columns),
        "skipped_empty_rows": skipped_empty_rows,
        "batch_rows": effective_batch_rows,
        "size_bytes": output_path.stat().st_size
    }


def convert_workbook(
    input_path,
    output_dir,
    batch_rows=DEFAULT_BATCH_ROWS
):
    input_path = Path(input_path)
    output_dir = Path(output_dir)

    if input_path.suffix.lower() != ".xlsx":
        raise ValueError("Expected XLSX input")

    if not input_path.is_file():
        raise FileNotFoundError(input_path)

    if type(batch_rows) is not int or batch_rows <= 0:
        raise ValueError("Invalid batch_rows")

    output_dir.mkdir(
        parents=True,
        exist_ok=False
    )

    workbook = load_workbook(
        filename=input_path,
        read_only=True,
        data_only=True,
        keep_links=False
    )

    results = []

    try:
        for index, sheet in enumerate(workbook.worksheets):

            output_path = (
                output_dir / f"sheet-{index:04d}.parquet"
            )

            result = convert_sheet(
                sheet,
                output_path,
                batch_rows=batch_rows
            )

            if result is not None:
                results.append(result)

        if not results:
            raise ValueError("No readable Excel sheets")

        if sum(item["records"] for item in results) == 0:
            raise ValueError("Workbook contains no records")

        return {
            "source_file": input_path.name,
            "format": "parquet",
            "sheet_count": len(results),
            "total_records": sum(
                item["records"]
                for item in results
            ),
            "sheets": results
        }

    finally:
        workbook.close()
