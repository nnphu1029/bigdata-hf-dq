"""Submission and review of independent hospital batches."""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from agent.harmonizer.catalog import SLOT_BY_NAME
from agent.harmonizer.models import MappingSpec
from agent.harmonizer.sql_compiler import dry_run_preview
from apps.views.stat_review import verify_panel, show_history
from apps.views.manual_review import editor, edit_history
from apps.components.db import database_engine
from apps.components.state import DEFAULT_GOLD_THRESHOLD
from apps.views.dq_review import load_review_proposals, _detail
from generator.single_source import SCHEMA_PRESETS
from hf_omop_demo import synthetic_reference as synth
from hf_omop_demo.gold import assess
from apps.views import registry_panel as panel
from hf_omop_demo.gold import pending_edits
from hf_omop_demo.registry_batches import (
    HOSPITALS,
    approve_mapping,
    batch_engine,
    initialize,
    list_batches,
    list_releases,
    release,
    requeue,
    review_current_batch,
    submit,
)

_STATE = {
    "queued": "Chờ nạp",
    "mapping": "Chờ duyệt ánh xạ",
    "dq_queued": "Chờ kết quả DQ",
    "review": "Chờ duyệt DQ / Gold",
    "released": "Đã phát hành Gold",
    "failed_prepare": "Nạp thất bại",
    "failed_dq": "DQ thất bại",
}


def _submit(engine, hospital: str | None) -> None:
    chosen = hospital or st.selectbox("Bệnh viện", HOSPITALS)
    upload_tab, synthetic_tab = st.tabs(["Gửi file", "Sinh dữ liệu giả lập"])
    with upload_tab, st.form("registry_submission", clear_on_submit=True):
        upload = st.file_uploader("File nguồn", type=["csv", "jsonl", "ndjson"])
        if st.form_submit_button("Gửi lô"):
            if upload is None:
                st.warning("Chọn một file nguồn.")
            else:
                st.session_state["registry_receipt"] = submit(
                    engine, chosen, upload.name, upload.getvalue()
                )
    with synthetic_tab, st.form("registry_generate"):
        preset = st.selectbox(
            "Cấu trúc dữ liệu",
            list(SCHEMA_PRESETS),
            format_func=lambda key: SCHEMA_PRESETS[key]["label"],
        )
        count = st.number_input(
            "Số dòng gốc",
            min_value=100,
            max_value=200_000,
            value=1_000,
            step=100,
            key="registry_synthetic_size",
        )
        seed = st.number_input("Seed", min_value=0, max_value=2**31 - 1, value=42)
        inject = st.checkbox(
            "Tiêm lỗi giả lập",
            value=True,
            help="Lỗi trùng lặp có thể làm số dòng Bronze lớn hơn số dòng gốc.",
        )
        if st.form_submit_button("Sinh và gửi lô"):
            st.session_state["registry_receipt"] = synth.generate(
                engine, chosen, preset, count, seed, inject
            )


def _edited_spec(spec: MappingSpec, edited: pd.DataFrame) -> MappingSpec:
    mappings = []
    for original, row in zip(spec.mappings, edited.to_dict("records"), strict=True):
        slot = SLOT_BY_NAME[row["semantic_slot"]]
        fields = {
            "semantic_slot": slot.slot,
            "target_table": slot.target_table,
            "unit": (row["unit"] or None) if slot.is_measurement else None,
            "date_format": (row["date_format"] or None) if slot.is_date else None,
            "gender_map": (row["gender_map"] or None)
            if slot.slot == "gender"
            else None,
        }
        if any(getattr(original, key) != value for key, value in fields.items()):
            original = original.model_copy(
                update={
                    **fields,
                    "decided_by": "human",
                    "needs_review": False,
                    "conflict": False,
                }
            )
        mappings.append(original)
    return spec.model_copy(update={"mappings": mappings})


def _mapping(engine, batch, isolated) -> None:
    batch_id = batch["batch_id"]
    spec = MappingSpec.model_validate_json(batch["mapping_json"])
    template = False
    if batch.get("origin") == "synthetic":
        preset = batch["filename"][6:].rsplit("_", 2)[0]
        template = st.checkbox(
            "Dùng khuôn cột và đơn vị của bộ sinh cho lượt demo",
            key="preset" + batch_id,
            help="Chỉ dùng khi bạn biết cấu trúc nguồn. Giữ tắt nếu đánh giá khả năng tự ánh xạ của Agent.",
        )
        if template:
            spec = synth.preset_mapping(spec, preset)
            st.caption(
                "Đang xem khuôn do người duyệt chọn. Kiểm tra trước khi xác nhận. Không dùng để đo độ chính xác của Agent."
            )
    fields = [
        "source_column",
        "semantic_slot",
        "unit",
        "date_format",
        "gender_map",
        "confidence",
        "needs_review",
    ]
    frame = pd.DataFrame(
        [m.model_dump(include=set(fields)) for m in spec.mappings], columns=fields
    ).fillna("")
    edited = st.data_editor(
        frame,
        hide_index=True,
        disabled=["source_column", "confidence", "needs_review"],
        column_config={
            "semantic_slot": st.column_config.SelectboxColumn(
                "Trường đích", options=list(SLOT_BY_NAME), required=True
            )
        },
        key=f"batch_map_{batch_id}_{template}",
        column_order=fields[:5] if template else fields,
    )
    reviewed = _edited_spec(spec, edited)
    fingerprint = reviewed.model_dump_json()
    if st.button("Chạy thử ánh xạ", key=f"batch_preview_{batch_id}"):
        preview = dry_run_preview(isolated, reviewed)
        st.session_state["registry_preview"] = (
            batch_id,
            fingerprint,
            preview["counts"],
        )
    preview = st.session_state.get("registry_preview")
    ready = bool(preview and preview[:2] == (batch_id, fingerprint))
    if ready:
        st.write(preview[2])
    reviewer = st.text_input(
        "Người duyệt ánh xạ", key=f"mapping_reviewer_{batch_id}"
    ).strip()
    if st.button(
        "Xác nhận nạp CDM và đưa vào hàng đợi DQ", disabled=not ready or not reviewer
    ):
        approve_mapping(engine, batch_id, reviewed, reviewer)
        st.rerun()


def _review(engine, batch, isolated) -> None:
    batch_id, run_id = batch["batch_id"], batch["run_id"]
    saved = "threshold_" + batch_id
    threshold = st.number_input(
        "Ngưỡng Gold (%)",
        min_value=1,
        max_value=100,
        step=1,
        value=st.session_state.get(saved, DEFAULT_GOLD_THRESHOLD),
        key="input_" + saved,
        help="Nhấn Enter để cập nhật ngưỡng cho lô này trong phiên demo.",
    )
    serial = "threshold_seq_" + batch_id
    if st.session_state.get(saved, DEFAULT_GOLD_THRESHOLD) != threshold:
        st.session_state[serial] = st.session_state.get(serial, 0) + 1
    st.session_state[saved] = threshold
    batch = {
        **batch,
        "gold_threshold": threshold,
        "threshold_seq": st.session_state.get(serial, 0),
    }
    proposals = load_review_proposals(isolated, run_id)
    feedback = st.session_state.pop("review_feedback", None)
    if feedback and feedback["run"] == run_id:
        if "error" in feedback:
            st.error(feedback["error"])
        else:
            st.success(feedback["message"])
    with isolated.connect() as source:
        current = assess(source, threshold)
        pending = pending_edits(source, run_id)
    valid = bool(current and current["run_id"] == run_id and not current["published"])
    panel.flow(5 if valid and current["passed"] and not pending else 4)
    if valid:
        panel.overview(engine, isolated, batch, current, pending)
    else:
        st.info(
            "Đang chờ kết quả hợp lệ. Có thể tiếp tục sửa các mục khác trước khi kiểm định lại."
        )
    if batch.get("origin") == "synthetic":
        st.caption(
            "Lô giả lập · Bản gốc trước tiêm lỗi đã lưu trong PostgreSQL. Tự đối chiếu khi sửa thủ công."
        )
    elif synth.legacy(batch):
        st.info(
            "Lô cũ chưa lưu bản gốc. Có thể tái tạo nếu dữ liệu khớp hoàn toàn với bộ sinh."
        )
        if st.button("Khôi phục bản gốc giả lập", key="restore" + batch_id):
            with st.spinner("Đang kiểm tra dữ liệu của lô cũ…"):
                synth.restore(engine, batch)
            st.rerun()
    st.subheader("Duyệt và sửa dữ liệu")
    if pending and not valid:
        st.caption(
            f"Còn {pending} phương án chờ xử lý. Duyệt hoặc từ chối từng phương án trước khi kiểm định lại."
        )
    if "operator_" + batch_id not in st.session_state:
        st.session_state["operator_" + batch_id] = st.session_state.get(
            "last_name_" + batch_id, ""
        )
    reviewer = st.text_input(
        "Người duyệt",
        key="operator_" + batch_id,
        help="Dùng chung cho sửa dữ liệu, xác minh và hoàn tác trong lô này.",
    ).strip()
    st.session_state["last_name_" + batch_id] = reviewer
    if not reviewer:
        st.caption("Nhập tên người duyệt trước khi sửa, xác minh hoặc hoàn tác.")
    task = st.radio(
        "Công việc",
        [
            "Đề xuất của Agent",
            "Sửa thủ công",
            "Xác minh thống kê",
            "Lịch sử sửa thủ công",
            "Lịch sử xác minh",
        ],
        key="work_" + batch_id,
        horizontal=True,
    )
    if task == "Sửa thủ công":
        if pending:
            st.info(
                "Duyệt hoặc từ chối các phương án của Agent trước khi sửa thủ công."
            )
        else:
            editor(engine, isolated, batch, reviewer)
    elif task == "Lịch sử sửa thủ công":
        edit_history(engine, isolated, batch, reviewer)
    elif task == "Lịch sử xác minh":
        show_history(isolated, batch)
    elif task == "Xác minh thống kê":
        if pending:
            st.info("Hãy xử lý các phương án của Agent trước khi xác minh.")
        elif valid:
            with review_current_batch(engine, batch_id, run_id):
                verify_panel(isolated, batch, reviewer, registry=engine)
        else:
            st.info(
                "Xác minh tạm khóa. Cần kết quả kiểm định hợp lệ cho dữ liệu hiện tại."
            )
    else:
        if proposals is None or proposals.empty:
            st.info("Không có đề xuất.")
        else:
            agent = proposals[proposals.ops_json.notna()]
            special = proposals[
                proposals.ops_json.isna()
                & ~proposals.rule_id.str.startswith("IQR_")
                & ~proposals.rule_id.isin(
                    [
                        "MEASUREMENT_RESULT_MISSING",
                        "MEASUREMENT_UNIT_UNMAPPED",
                        "MEASUREMENT_OUTSIDE_RECORDED_RANGE",
                        "IF_PATIENT_YEAR_FEATURES",
                    ]
                )
            ]
            st.caption(
                "Duyệt hoặc từ chối phương án có sẵn. Tìm phương án đã áp dụng ở đây để hoàn tác trong lần kiểm định này."
            )
            if len(agent):
                idx = agent.sort_values(
                    "status", key=lambda col: col.ne("pending"), kind="stable"
                ).set_index("group_id", drop=False)

                def describe(gid):
                    x = idx.loc[gid]
                    label = {
                        "approved": "Đã áp dụng",
                        "pending": "Chờ duyệt",
                        "rejected": "Đã từ chối",
                    }.get(x.status, x.status)
                    return f"{label} · {x.rule_id} · {x.issue_count} phát hiện"

                gid = st.selectbox(
                    "Phương án xử lý",
                    list(idx.index),
                    format_func=describe,
                    key="agent" + run_id + str(pending),
                )
                with review_current_batch(engine, batch_id, run_id):
                    _detail(isolated, idx.loc[gid], reviewer)
            else:
                st.info(
                    "Không còn phương án sửa tự động ở lượt này. Xem Sửa thủ công hoặc Xác minh thống kê."
                )
            if len(special):
                st.write("Cảnh báo khác cần rà soát tại nguồn")
                st.dataframe(
                    special[["rule_id", "issue_count", "recommendation"]].rename(
                        columns={
                            "rule_id": "Quy tắc",
                            "issue_count": "Số phát hiện",
                            "recommendation": "Hướng xử lý",
                        }
                    ),
                    hide_index=True,
                )
    st.divider()
    panel.publish(engine, batch, current if valid else None, pending, reviewer)


def _bronze_preview(batch: dict) -> None:
    count = batch["bronze_rows"]
    if count is None:
        st.caption("Chưa có số dòng Bronze cho lô này.")
        return
    st.caption(f"{count:,} dòng Bronze · Mã lô {batch['batch_id']}")
    if st.checkbox("Xem tối đa 25 dòng Bronze", key=f"bronze_rows_{batch['batch_id']}"):
        with batch_engine(batch["batch_id"]) as isolated, isolated.connect() as conn:
            rows = pd.read_sql_query("SELECT * FROM bronze.raw_source LIMIT 25", conn)
        st.dataframe(rows, hide_index=True)


def render_registry_batches() -> None:
    hospital = os.getenv("HF_SUBMISSION_HOSPITAL") or None
    if hospital and hospital not in HOSPITALS:
        st.error("HF_SUBMISSION_HOSPITAL phải là A, B hoặc C.")
        return
    panel.theme()
    st.header(f"Gửi lô · Bệnh viện {hospital}" if hospital else "Quản lý lô bệnh viện")
    engine = database_engine()
    try:
        initialize(engine)
        with st.expander(
            "Tiếp nhận lô mới · Gửi tệp hoặc sinh dữ liệu",
            expanded=not list_batches(engine, hospital),
        ):
            _submit(engine, hospital)
        receipt = st.session_state.pop("registry_receipt", None)
        if receipt:
            st.success(f"Đã tiếp nhận lô {receipt}")
            st.session_state["registry_hospital_filter"] = "Tất cả"
            st.session_state["active_bid"] = receipt
        left, center, right = st.columns([2, 5, 1.8], vertical_alignment="bottom")
        right.button("Cập nhật trạng thái")
        hospital_filter = hospital or left.selectbox(
            "Lọc theo bệnh viện",
            ["Tất cả", *HOSPITALS],
            key="registry_hospital_filter",
        )
        batches = list_batches(
            engine, None if hospital_filter == "Tất cả" else hospital_filter
        )
        if batches:
            with st.expander(f"Danh sách lô · {len(batches)}"):
                st.dataframe(
                    [
                        {
                            "Lô": b["batch_id"],
                            "Bệnh viện": b["hospital"],
                            "Tệp": b["filename"],
                            "Dòng Bronze": b["bronze_rows"],
                            "Trạng thái": _STATE[b["state"]],
                        }
                        for b in batches
                    ],
                    hide_index=True,
                    column_config={
                        "Dòng Bronze": st.column_config.NumberColumn(format="%d")
                    },
                )
            by_id = {b["batch_id"]: b for b in batches}
            if st.session_state.get("active_bid") not in by_id:
                st.session_state["active_bid"] = next(iter(by_id))
            batch_id = center.selectbox(
                "Chọn lô",
                list(by_id),
                key="active_bid",
                format_func=lambda key: (
                    f"{by_id[key]['hospital']} · {by_id[key]['filename']} · {key[:8]}"
                ),
            )
            batch = by_id[batch_id]
            state = batch["state"]
            st.subheader(_STATE[state])
            if state != "review" or hospital:
                panel.flow(
                    {
                        "queued": 1,
                        "mapping": 2,
                        "dq_queued": 3,
                        "released": 6,
                        "review": 4,
                        "failed_dq": 3,
                    }.get(state, 1)
                )
            if state in ("queued", "dq_queued"):
                panel.watch(batch_id, state)
            _bronze_preview(batch)
            if hospital:
                return
            if st.session_state.get("registry_selected_batch") != batch_id:
                for key in (
                    "review_status",
                    "review_kind",
                    "review_choice",
                    "review_feedback",
                ):
                    st.session_state.pop(key, None)
                st.session_state["registry_selected_batch"] = batch_id
            if batch["state"] == "released" and batch["run_id"]:
                with batch_engine(batch_id) as isolated:
                    rec = next(
                        (r for r in list_releases(engine) if r["batch_id"] == batch_id),
                        None,
                    )
                    if rec:
                        st.success(
                            f"Đã phát hành {rec['person_count']} hồ sơ · Người phát hành {rec['released_by'] or 'chưa ghi nhận ở bản cũ'}"
                        )
                        if rec["total_count"]:
                            panel.summary(
                                engine,
                                batch,
                                {
                                    "total": rec["total_count"],
                                    "eligible": rec["person_count"],
                                    "percent": 100
                                    * rec["person_count"]
                                    / rec["total_count"],
                                },
                                rec["remaining"],
                                rec,
                            )
                    mode = st.radio(
                        "Lịch sử lô đã phát hành",
                        ["Sửa thủ công", "Xác minh"],
                        horizontal=True,
                        key="released" + batch_id,
                    )
                    if mode == "Xác minh":
                        show_history(isolated, batch)
                    else:
                        edit_history(engine, isolated, batch)
            if batch["error"]:
                st.warning(batch["error"])
                if st.button("Đưa lô vào hàng đợi lại"):
                    requeue(engine, batch_id)
                    st.rerun()
            if batch["state"] in {"mapping", "review"}:
                with batch_engine(batch_id) as isolated:
                    if batch["state"] == "mapping":
                        _mapping(engine, batch, isolated)
                    else:
                        _review(engine, batch, isolated)
        if hospital:
            return
        st.subheader("Các lô đã vào Gold chung")
        releases = [
            r
            for r in list_releases(engine)
            if hospital_filter == "Tất cả" or r["hospital"] == hospital_filter
        ]
        if releases:
            st.dataframe(
                [
                    {
                        "Bệnh viện": r["hospital"],
                        "Hồ sơ": r["person_count"],
                        "Ngưỡng (%)": r["threshold"],
                        "Người phát hành": r["released_by"] or "Chưa ghi nhận",
                        "Giờ Việt Nam": panel.format_ts_vn(
                            r["released_at"], "%d/%m/%Y %H:%M:%S"
                        ),
                        "Mã lô": r["batch_id"],
                        "Lượt DQ": r["run_id"],
                    }
                    for r in releases
                ],
                hide_index=True,
            )
        else:
            st.caption("Chưa có lô đã phát hành.")
    except ValueError as exc:
        st.error(str(exc))
    except Exception:
        st.error(
            "Không thể hoàn tất thao tác. Kiểm tra cấu hình PostgreSQL và thử lại."
        )
