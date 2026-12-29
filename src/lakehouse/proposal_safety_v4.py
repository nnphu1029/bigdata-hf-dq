"""Safety validation for V4 correction proposals."""

from collections import defaultdict
from dataclasses import replace
from datetime import date

from lakehouse.correction_policy_v4 import (
    UPDATE_RULES,
    DELETE_RULES,
    drug_duration_mismatch,
)


def manual_review(proposal, reason):
    return replace(
        proposal,
        ops=[],
        fix_type="MANUAL",
        risk="high",
        confidence=0.0,
        sql_preview=None,
        recommendation=(
            "Cần đánh giá thủ công trước khi hiệu chỉnh."
        ),
        explanation=(
            f"{proposal.explanation}\n"
            f"Kiểm tra an toàn V4: {reason}"
        ).strip(),
    )


def as_date(value):
    if value is None:
        return None
    return date.fromisoformat(str(value))


def enforce_proposal_safety(proposal, reader, findings):

    if not proposal.ops:
        return proposal

    rule = proposal.rule_id

    if rule not in UPDATE_RULES and rule not in DELETE_RULES:
        return manual_review(
            proposal,
            "Luật chưa được bộ thực thi V4 hỗ trợ.",
        )

    if reader is None:
        return manual_review(
            proposal,
            "Thiếu snapshot để kiểm tra đề xuất.",
        )

    if rule in DELETE_RULES:
        table = DELETE_RULES[rule]

        if any(
            op.kind != "delete" or op.table != table
            for op in proposal.ops
        ):
            return manual_review(
                proposal,
                "Thao tác DELETE không được hỗ trợ.",
            )

        return proposal

    table, start_col, end_col = UPDATE_RULES[rule]
    columns = {start_col, end_col}

    grouped = defaultdict(dict)

    for op in proposal.ops:
        if (
            op.kind != "update"
            or op.table != table
            or op.column not in columns
        ):
            return manual_review(
                proposal,
                "Thao tác UPDATE không được hỗ trợ.",
            )

        grouped[op.record_id][op.column] = op

    if set(grouped) != {rid for rid, _ in findings}:
        return manual_review(
            proposal,
            "Đề xuất chưa bao phủ toàn bộ bản ghi vi phạm.",
        )

    for rid, changes in grouped.items():

        row = reader.rows.get(rid)

        if row is None or set(changes) != columns:
            return manual_review(
                proposal,
                "Thiếu snapshot hoặc thao tác hoán đổi ngày.",
            )

        try:
            old_start = as_date(row[start_col])
            old_end = as_date(row[end_col])

            new_start = as_date(changes[start_col].new)
            new_end = as_date(changes[end_col].new)

            if (
                old_start is None
                or old_end is None
                or old_start <= old_end
                or new_start != old_end
                or new_end != old_start
                or as_date(changes[start_col].old) != old_start
                or as_date(changes[end_col].old) != old_end
            ):
                return manual_review(
                    proposal,
                    "Hoán đổi ngày không hợp lệ.",
                )

            if any(
                row.get(col.replace("_date", "_datetime"))
                is not None
                for col in columns
            ):
                return manual_review(
                    proposal,
                    "Cần xác minh tính nhất quán ngày và giờ.",
                )

            if rule == "DRUG_DATE_ORDER":

                supply = row["days_supply"]

                before = drug_duration_mismatch(
                    old_start, old_end, supply
                )

                after = drug_duration_mismatch(
                    new_start, new_end, supply
                )

                if after and not before:
                    return manual_review(
                        proposal,
                        "Hoán đổi ngày có thể phát sinh "
                        "DRUG_DURATION_MISMATCH. "
                        "Cần đối chiếu ngày sử dụng thuốc "
                        "và days_supply với dữ liệu nguồn.",
                    )

        except (KeyError, TypeError, ValueError):
            return manual_review(
                proposal,
                "Không đủ dữ liệu hợp lệ để xác minh an toàn.",
            )

    return proposal
