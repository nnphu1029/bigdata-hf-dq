"""Submission and review of independent hospital batches."""
from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from agent.harmonizer.catalog import SLOT_BY_NAME
from agent.harmonizer.models import MappingSpec
from agent.harmonizer.sql_compiler import dry_run_preview
from apps.components.db import database_engine
from apps.components.state import DEFAULT_GOLD_THRESHOLD
from apps.views.dq_review import load_review_proposals, render_dq_review_tab
from generator.single_source import SCHEMA_PRESETS, build_single_source_dataset
from hf_omop_demo.gold import assess
from hf_omop_demo.registry_batches import (
    HOSPITALS, approve_mapping, batch_engine, initialize, list_batches, list_releases, release,
    requeue, review_current_batch, submit,
)

_STATE = {
    "queued": "Chờ nạp", "mapping": "Chờ duyệt ánh xạ", "dq_queued": "Chờ kết quả DQ",
    "review": "Chờ duyệt DQ / Gold", "released": "Đã phát hành Gold",
    "failed_prepare": "Nạp thất bại", "failed_dq": "DQ thất bại",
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
                st.session_state["registry_receipt"] = submit(engine, chosen, upload.name, upload.getvalue())
    with synthetic_tab, st.form("registry_generate"):
        preset = st.selectbox(
            "Cấu trúc dữ liệu", list(SCHEMA_PRESETS),
            format_func=lambda key: SCHEMA_PRESETS[key]["label"],
        )
        count = st.number_input("Số dòng gốc", min_value=100, max_value=200_000, value=1_000,
                                step=100, key="registry_synthetic_size")
        seed = st.number_input("Seed", min_value=0, max_value=2**31 - 1, value=42)
        inject = st.checkbox("Tiêm lỗi giả lập", value=True,
                             help="Lỗi trùng lặp có thể làm số dòng Bronze lớn hơn số dòng gốc.")
        if st.form_submit_button("Sinh và gửi lô"):
            data = build_single_source_dataset(n=count, seed=seed, rates=None if inject else {}, preset=preset)
            payload = data["df"].to_csv(index=False).encode("utf-8")
            filename = f"synth_{preset}_{count}_seed{seed}.csv"
            st.session_state["registry_receipt"] = submit(engine, chosen, filename, payload)
    if receipt := st.session_state.get("registry_receipt"):
        st.success(f"Đã nhận lô {receipt}.")


def _edited_spec(spec: MappingSpec, edited: pd.DataFrame) -> MappingSpec:
    mappings = []
    for original, row in zip(spec.mappings, edited.to_dict("records"), strict=True):
        slot = SLOT_BY_NAME[row["semantic_slot"]]
        fields = {
            "semantic_slot": slot.slot,
            "target_table": slot.target_table,
            "unit": (row["unit"] or None) if slot.is_measurement else None,
            "date_format": (row["date_format"] or None) if slot.is_date else None,
            "gender_map": (row["gender_map"] or None) if slot.slot == "gender" else None,
        }
        if any(getattr(original, key) != value for key, value in fields.items()):
            original = original.model_copy(update={**fields, "decided_by": "human",
                                                   "needs_review": False, "conflict": False})
        mappings.append(original)
    return spec.model_copy(update={"mappings": mappings})


def _mapping(engine, batch, isolated) -> None:
    batch_id = batch["batch_id"]
    spec = MappingSpec.model_validate_json(batch["mapping_json"])
    fields = ["source_column", "semantic_slot", "unit", "date_format", "gender_map", "confidence", "needs_review"]
    frame = pd.DataFrame([m.model_dump(include=set(fields)) for m in spec.mappings], columns=fields).fillna("")
    edited = st.data_editor(
        frame, hide_index=True, disabled=["source_column", "confidence", "needs_review"],
        column_config={"semantic_slot": st.column_config.SelectboxColumn("Trường đích", options=list(SLOT_BY_NAME), required=True)},
        key=f"batch_map_{batch_id}",
    )
    reviewed = _edited_spec(spec, edited)
    fingerprint = reviewed.model_dump_json()
    if st.button("Chạy thử ánh xạ", key=f"batch_preview_{batch_id}"):
        preview = dry_run_preview(isolated, reviewed)
        st.session_state["registry_preview"] = (batch_id, fingerprint, preview["counts"])
    preview = st.session_state.get("registry_preview")
    ready = bool(preview and preview[:2] == (batch_id, fingerprint))
    if ready:
        st.write(preview[2])
    reviewer = st.text_input("Người duyệt ánh xạ", key=f"mapping_reviewer_{batch_id}").strip()
    if st.button("Xác nhận nạp CDM và đưa vào hàng đợi DQ", disabled=not ready or not reviewer):
        approve_mapping(engine, batch_id, reviewed, reviewer)
        st.rerun()


def _review(engine, batch, isolated) -> None:
    batch_id, run_id = batch["batch_id"], batch["run_id"]
    proposals = load_review_proposals(isolated, run_id)
    feedback = st.session_state.pop("review_feedback", None)
    if feedback and feedback["run"] == run_id:
        if "error" in feedback:
            st.error(feedback["error"])
        else:
            st.success(feedback["message"])
    with review_current_batch(engine, batch_id, run_id):
        render_dq_review_tab(isolated, run_id, proposals, compact=True)
    if st.button("Đưa lô vào hàng đợi kiểm tra lại"):
        requeue(engine, batch_id)
        st.rerun()
    threshold = st.number_input("Ngưỡng Gold (%)", 0, 100, DEFAULT_GOLD_THRESHOLD)
    with isolated.connect() as source:
        gate = assess(source, threshold)
    ready = bool(gate and gate["passed"] and gate["run_id"] == run_id)
    if gate:
        st.write(f"{gate['eligible']:,}/{gate['total']:,} bệnh nhân đủ điều kiện")
    if st.button("Phát hành vào Gold chung", disabled=not ready, type="primary"):
        release(engine, batch_id, threshold)
        st.rerun()


def _bronze_preview(batch: dict) -> None:
    count = batch["bronze_rows"]
    if count is None:
        st.caption("Chưa có số dòng Bronze cho lô này.")
        return
    st.metric("Dòng Bronze của lô", f"{count:,}")
    if st.checkbox("Xem tối đa 25 dòng Bronze", key=f"bronze_rows_{batch['batch_id']}"):
        with batch_engine(batch["batch_id"]) as isolated, isolated.connect() as conn:
            rows = pd.read_sql_query("SELECT * FROM bronze.raw_source LIMIT 25", conn)
        st.dataframe(rows, hide_index=True)


def render_registry_batches() -> None:
    hospital = os.getenv("HF_SUBMISSION_HOSPITAL") or None
    if hospital and hospital not in HOSPITALS:
        st.error("HF_SUBMISSION_HOSPITAL phải là A, B hoặc C.")
        return
    st.title(f"Gửi lô · Bệnh viện {hospital}" if hospital else "Lô bệnh viện và Gold")
    engine = database_engine()
    try:
        initialize(engine)
        _submit(engine, hospital)
        st.button("Cập nhật trạng thái")
        hospital_filter = hospital or st.selectbox(
            "Lọc theo bệnh viện", ["Tất cả", *HOSPITALS], key="registry_hospital_filter",
        )
        batches = list_batches(engine, None if hospital_filter == "Tất cả" else hospital_filter)
        if batches:
            st.dataframe([{"Lô": b["batch_id"], "Bệnh viện": b["hospital"], "Tệp": b["filename"],
                           "Dòng Bronze": b["bronze_rows"], "Trạng thái": _STATE[b["state"]]} for b in batches],
                         hide_index=True, column_config={"Dòng Bronze": st.column_config.NumberColumn(format="%d")})
            by_id = {b["batch_id"]: b for b in batches}
            batch_id = st.selectbox("Chọn lô", list(by_id),
                                    format_func=lambda key: f"{by_id[key]['hospital']} · {by_id[key]['filename']} · {key[:8]}")
            batch = by_id[batch_id]
            _bronze_preview(batch)
            if hospital:
                return
            if st.session_state.get("registry_selected_batch") != batch_id:
                for key in ("review_status", "review_kind", "review_choice", "review_feedback"):
                    st.session_state.pop(key, None)
                st.session_state["registry_selected_batch"] = batch_id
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
        if releases := list_releases(engine):
            st.dataframe(releases, hide_index=True)
    except ValueError as exc:
        st.error(str(exc))
    except Exception:
        st.error("Không thể hoàn tất thao tác. Kiểm tra cấu hình PostgreSQL và thử lại.")
