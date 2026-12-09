import os
import random
import tempfile
import time

import pandas as pd
import streamlit as st

from agent.harmonizer.catalog import (
    ALL_ALLOWED_UNITS,
    ALL_SLOT_NAMES,
    DATE_FORMAT_CHOICES,
    GENDER_MAP_PRESETS,
    SLOT_BY_NAME,
)
from agent.harmonizer.models import ColumnMapping, MappingSpec
from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import dry_run_preview, get_bronze_columns, validate_mapping_spec
from demo_db import safe_query
from generator import generate as gen
from generator.single_source import SCHEMA_PRESETS, build_single_source_dataset
from hf_omop_demo.db import get_engine
from hf_omop_demo.source_loader import load_single_source_dataframe, read_uploaded_file
from loader import load_bronze as lb
from pipeline import demo

# (mã lỗi, tên hiển thị, mô tả ngắn)
ERRORS = [
    ("missing",   "Thiếu giá trị",      "Xóa LVEF hoặc NT-proBNP (chia đều hai trường)"),
    ("range",     "Ngoài phạm vi",      "LVEF nhận giá trị 101-199 %"),
    ("unit",      "Sai đơn vị",         "Creatinine nhập nhầm mg/dL <-> umol/L (hệ số 88,4)"),
    ("temporal",  "Sai thời gian",      "Xuất viện hoặc tử vong trước ngày nhập viện"),
    ("coding",    "Sai mã ICD-10",      "Mã gõ sai, ví dụ I5O.9, 150.9, X50.9"),
    ("outlier",   "Ngoại lệ đa chiều",  "NT-proBNP rất thấp nhưng NYHA IV và LVEF thấp"),
    ("duplicate", "Trùng lặp",          "Sao chép bản ghi sang một mã bản ghi mới"),
]
CDM_ERRORS = [
    ("missing", "Thiếu kết quả đo", "Giữ bản ghi LVEF hoặc NT-proBNP, bỏ kết quả số"),
    ("range", "Ngoài khoảng nguồn", "LVEF vượt khoảng tham chiếu đã ghi trên bản ghi giả lập"),
    ("unit", "Đơn vị chưa ánh xạ", "Gán đơn vị nguồn chưa có mapping cho creatinine"),
    ("temporal", "Sai thời gian sự kiện", "Ngày kết thúc chẩn đoán hoặc phơi nhiễm thuốc trước ngày bắt đầu"),
    ("coding", "Concept ID âm", "Gán ID âm cho chẩn đoán để kiểm tra luật concept ID"),
    ("outlier", "Ngoại lệ kỳ hiện tại", "NT-proBNP và nhịp tim cao cùng LVEF thấp"),
    ("duplicate", "Trùng lặp", "Sao chép một sự kiện sang mã nguồn mới"),
]
HOSPITALS = [
    ("hospital_a", "Bệnh viện A", "CSV · ngày dd/mm/yyyy · NYHA chữ La Mã", "ma_ban_ghi"),
    ("hospital_b", "Bệnh viện B", "CSV · ngày ISO · creatinine umol/L",      "record_id"),
    ("hospital_c", "Bệnh viện C", "JSON lines · giới 1/2 · ICD không dấu chấm", "id"),
]


def pct_to_rate(pct):
    return round(float(pct), 1) / 100


def set_all(prefix, v):
    for k in gen.ERROR_RATES:
        st.session_state[f"{prefix}use_{k}"] = v


def reset_rates(prefix):
    for k, rate in gen.ERROR_RATES.items():
        st.session_state[f"{prefix}rate_{k}"] = round(rate * 100, 1)
        st.session_state[f"{prefix}use_{k}"] = True


def render(*, cdm=False, report=None):
    report = report or (lambda message: None)
    if cdm:
        _render_cdm_single_source(report=report)
        return
    _render_legacy_three_hospitals(report=report)


def _render_cdm_single_source(*, report):
    errors = CDM_ERRORS
    prefix = "cdm_"
    config = st.session_state.get(f"{prefix}generation_config", {})
    saved_rates = config.get("rates", gen.ERROR_RATES)
    for k, _, _ in errors:
        st.session_state.setdefault(f"{prefix}use_{k}", k in saved_rates)
        st.session_state.setdefault(f"{prefix}rate_{k}", round(saved_rates.get(k, gen.ERROR_RATES[k]) * 100, 1))

    st.caption(
        "Cổng nạp 1 nguồn bảng phẳng duy nhất (upload file bệnh viện bất kỳ hoặc sinh từ preset). "
        "Harmonization Agent đọc mẫu cột -> đề xuất mapping sang 4 bảng OMOP CDM 5.4 -> duyệt HITL -> biên dịch SQL nạp cdm.*."
    )

    # ---- Bước 1: Chọn / Sinh 1 nguồn duy nhất --------------------------------------
    st.subheader("1. Chọn nguồn dữ liệu đầu vào")
    src_tabs = st.tabs(["Upload file bệnh viện (CSV / JSONL)", "Sinh 1 nguồn giả lập theo Preset"])

    with src_tabs[0]:
        uploaded = st.file_uploader(
            "Tải lên 1 bảng phẳng (.csv hoặc .jsonl / .ndjson)",
            type=["csv", "jsonl", "ndjson"],
            key="cdm_uploaded_file",
        )
        if uploaded is not None:
            file_token = f"{uploaded.name}:{uploaded.size}"
            if st.session_state.get("cdm_upload_token") != file_token:
                try:
                    df_up = read_uploaded_file(uploaded.getvalue(), uploaded.name)
                except Exception as exc:
                    st.error(f"Không đọc được file {uploaded.name}: {exc}")
                else:
                    st.session_state["cdm_upload_token"] = file_token
                    st.session_state["cdm_dataset"] = {
                        "mode": "upload",
                        "source_name": uploaded.name,
                        "preset": "uploaded",
                        "df": df_up,
                        "truth": None,
                        "clean": None,
                        "n": len(df_up),
                        "n_dup": 0,
                        "seed": None,
                        "rates": {},
                        "seconds": 0.0,
                        "ground_truth_mapping": None,
                    }
                    st.session_state["cdm_dataset_pending"] = True
                    report(f"Đã đọc file nguồn '{uploaded.name}' ({len(df_up):,} dòng x {len(df_up.columns)} cột).")

    with src_tabs[1]:
        preset_keys = list(SCHEMA_PRESETS.keys())
        preset = st.selectbox(
            "Chọn cấu trúc schema bệnh viện giả lập",
            preset_keys,
            index=preset_keys.index(config.get("preset", "unseen_vn_abbrev"))
            if config.get("preset") in preset_keys
            else preset_keys.index("unseen_vn_abbrev"),
            format_func=lambda key: SCHEMA_PRESETS[key]["label"],
            key="cdm_preset_choice",
        )
        c1, c2, c3 = st.columns([2, 2, 3])
        n = c1.number_input(
            "Số bản ghi gốc", min_value=1_000, max_value=200_000, value=config.get("n", 1_000), step=1_000,
            help="Chưa tính các bản ghi trùng lặp được thêm vào.",
        )
        rand_seed = c3.checkbox("Dùng seed ngẫu nhiên mỗi lần sinh", value=config.get("random_seed", False))
        seed = c2.number_input(
            "Seed", min_value=0, max_value=2**31 - 1, value=config.get("seed", 42), step=1, disabled=rand_seed,
        )

        with st.expander("Cấu hình lỗi chèn vào nguồn giả lập", expanded=False):
            b1, b2, b3, _ = st.columns([1, 1, 1, 4])
            b1.button("Chọn tất cả", on_click=set_all, args=(prefix, True), use_container_width=True)
            b2.button("Bỏ chọn tất cả", on_click=set_all, args=(prefix, False), use_container_width=True)
            b3.button("Về mặc định", on_click=reset_rates, args=(prefix,), use_container_width=True)

            rates = {}
            for k, name, desc in errors:
                r1, r2, r3, r4 = st.columns([3, 5, 2, 2])
                use = r1.checkbox(name, key=f"{prefix}use_{k}")
                r2.caption(desc)
                pct = r3.number_input(
                    f"Tỷ lệ {name}", min_value=0.0, max_value=30.0, step=0.1, format="%.1f",
                    key=f"{prefix}rate_{k}", disabled=not use, label_visibility="collapsed",
                )
                if use and pct > 0:
                    rates[k] = pct_to_rate(pct)
                r4.write(f"~{int(n * rates[k]):,}" if k in rates else "không chèn")

        st.session_state[f"{prefix}generation_config"] = {
            "n": int(n), "seed": int(seed), "random_seed": rand_seed, "rates": rates, "preset": preset,
        }
        g_col, clr_col = st.columns(2)
        if g_col.button("Sinh nguồn dữ liệu", type="primary"):
            generate(cdm=True, report=report)
        if clr_col.button("Xóa nguồn xem trước", disabled="cdm_dataset" not in st.session_state):
            for key in ("cdm_dataset", "cdm_dataset_pending", "cdm_upload_token", "cdm_bronze_profile", "cdm_mapping_spec", "cdm_dry_run"):
                st.session_state.pop(key, None)
            report("Đã xóa nguồn dữ liệu xem trước.")
            st.rerun()

    ds = st.session_state.get("cdm_dataset")
    if ds is not None:
        df_src = ds["df"]
        m = st.columns(4)
        m[0].metric("Nguồn dữ liệu", ds.get("source_name", ds["preset"]))
        m[1].metric("Tổng số dòng", f"{len(df_src):,}")
        m[2].metric("Số cột nguồn", f"{len(df_src.columns)}")
        m[3].metric("Lỗi chèn (ground truth)", f"{len(ds['truth']):,}" if ds.get("truth") is not None else "N/A (file upload)")
        with st.expander("Xem trước 30 dòng dữ liệu nguồn thô", expanded=False):
            st.dataframe(df_src.head(30), hide_index=True, use_container_width=True)

        # ---- Bước 2: Nạp vào bronze.raw_source -----------------------------------
        st.subheader("2. Nạp nguồn vào kho Bronze (bronze.raw_source)")
        if st.button("Nạp vào Bronze", type="primary"):
            ingest_single_to_bronze(report=report)

    ing = st.session_state.get("cdm_ingestion")
    if ing and ing.get("upload"):
        up = ing["upload"]
        st.success(f"Đã nạp `{up['source_name']}` vào `{up['source_table']}` ({up['row_count']:,} dòng x {up['column_count']} cột).")

    # ---- Bước 3: Harmonization Agent & HITL Review -------------------------------
    profile = st.session_state.get("cdm_bronze_profile")
    if profile is None:
        return

    st.subheader("3. Harmonization Agent & Duyệt ánh xạ (HITL)")
    cfg1, cfg2, cfg3, cfg4 = st.columns(4)
    mode = cfg1.selectbox("Chế độ Agent", ["hybrid", "decision_only", "llm_only", "heuristic"], index=0)
    dec_default = os.getenv("DECISION_BACKEND", "heuristic")
    dec_choices = ["heuristic", "liquid_api", "kaggle_http", "jev_api"]
    dec_backend = cfg2.selectbox(
        "System-1 Decision Backend",
        dec_choices,
        index=dec_choices.index(dec_default) if dec_default in dec_choices else 0,
    )
    llm_default = os.getenv("LLM_BACKEND", "google_ai_studio")
    llm_choices = ["google_ai_studio", "openai_compatible", "none"]
    llm_backend = cfg3.selectbox(
        "System-2 LLM Fallback",
        llm_choices,
        index=llm_choices.index(llm_default) if llm_default in llm_choices else 0,
    )
    llm_model = cfg4.text_input("Model System-2", value=os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"))

    dec_url = ""
    dec_model = ""
    if dec_backend in ("kaggle_http", "jev_api", "liquid_api"):
        u1, u2 = st.columns([3, 2])
        default_url = (
            (os.getenv("DECISION_API_URL") or "https://api.liquid.ai/decisions/v1/systemone")
            if dec_backend in ("liquid_api", "jev_api")
            else (os.getenv("DECISION_API_URL") or "")
        )
        default_mod = (
            (os.getenv("DECISION_MODEL") or "d1.2")
            if dec_backend in ("liquid_api", "jev_api")
            else "LiquidAI/d1-2B"
        )
        dec_url = u1.text_input("Endpoint URL (Liquid API / Kaggle tunnel)", value=default_url)
        dec_model = u2.text_input("Model System-1", value=default_mod)

    if st.button("Phân tích & Đề xuất Mapping", type="primary"):
        try:
            with st.spinner("Harmonization Agent đang phân tích phân bố cột và suy luận ánh xạ OMOP..."):
                orch = create_orchestrator_from_env(
                    decision_backend_name=dec_backend,
                    decision_api_url=dec_url or None,
                    decision_model=dec_model or None,
                    llm_backend_name=llm_backend,
                    llm_model=llm_model,
                )
                spec = orch.propose_mapping(profile, mode=mode, source_table="bronze.raw_source")
        except Exception as exc:
            report(f"Lỗi Harmonization Agent: {exc}")
            st.error(f"Phân tích mapping thất bại: {exc}")
        else:
            st.session_state["cdm_mapping_spec"] = spec
            st.session_state.pop("cdm_dry_run", None)
            report(
                f"Agent ({spec.metrics.mode}) đề xuất xong {spec.metrics.total_columns} cột · "
                f"System-1: {spec.metrics.system1_resolved}, LLM: {spec.metrics.escalated_to_llm} "
                f"({spec.metrics.latency_ms:.0f} ms)."
            )

    spec: MappingSpec | None = st.session_state.get("cdm_mapping_spec")
    if spec is None:
        return

    met = spec.metrics
    mc = st.columns(5)
    mc[0].metric("Tổng cột", met.total_columns)
    mc[1].metric("System-1 xử lý", met.system1_resolved)
    mc[2].metric("Escalate LLM", f"{met.escalated_to_llm} ({met.escalation_rate:.0%})")
    mc[3].metric("Thời gian", f"{met.latency_ms:.0f} ms")
    mc[4].metric("Input tokens", f"{met.input_tokens:,}")

    editor_df = pd.DataFrame([
        {
            "source_column": m.source_column,
            "semantic_slot": m.semantic_slot,
            "target_table": m.target_table,
            "unit": m.unit or "",
            "date_format": m.date_format or "",
            "gender_map": m.gender_map or "",
            "confidence": m.confidence,
            "margin": m.margin,
            "decided_by": m.decided_by,
            "needs_review": m.needs_review,
            "explanation": m.explanation,
        }
        for m in spec.mappings
    ])

    st.caption("Kiểm tra và chỉnh tay trực tiếp ánh xạ bên dưới nếu cần trước khi chạy dry-run hoặc nạp vào OMOP CDM.")
    edited_df = st.data_editor(
        editor_df,
        use_container_width=True,
        hide_index=True,
        disabled=["source_column", "target_table", "confidence", "margin", "decided_by"],
        column_config={
            "semantic_slot": st.column_config.SelectboxColumn("OMOP Slot", options=list(ALL_SLOT_NAMES), required=True),
            "unit": st.column_config.SelectboxColumn("Đơn vị nguồn", options=["", *ALL_ALLOWED_UNITS]),
            "date_format": st.column_config.SelectboxColumn("Định dạng ngày", options=["", *DATE_FORMAT_CHOICES]),
            "gender_map": st.column_config.SelectboxColumn("Mã hóa giới tính", options=["", *GENDER_MAP_PRESETS]),
            "confidence": st.column_config.NumberColumn("Tin cậy", format="%.3f"),
            "margin": st.column_config.NumberColumn("Margin", format="%.3f"),
        },
        key="cdm_mapping_editor",
    )

    edited_spec = _spec_from_editor(spec, edited_df)
    engine = get_engine()
    avail_cols = get_bronze_columns(engine, edited_spec.source_table)
    val_errors = validate_mapping_spec(edited_spec, avail_cols)
    if val_errors:
        st.error("Cần sửa các lỗi ánh xạ sau trước khi nạp OMOP:\n- " + "\n- ".join(val_errors))

    dry_col, apply_col = st.columns(2)
    if dry_col.button("Xem trước 4 bảng OMOP (Dry-run)", disabled=bool(val_errors), use_container_width=True):
        try:
            with st.spinner("Đang chạy thử ETL trong giao dịch tạm (không ghi vào cdm.*)..."):
                preview = dry_run_preview(engine, edited_spec, sample_rows=200, preview_rows=15)
        except Exception as exc:
            st.error(f"Dry-run thất bại: {exc}")
        else:
            st.session_state["cdm_dry_run"] = preview
            report("Đã chạy dry-run xem trước 4 bảng OMOP trên mẫu 200 dòng.")

    dry = st.session_state.get("cdm_dry_run")
    if dry:
        st.markdown("**Kết quả xem trước trên mẫu (Dry-run)**")
        dc = st.columns(4)
        for idx, tbl in enumerate(("person", "condition_occurrence", "measurement", "drug_exposure")):
            dc[idx].metric(f"cdm.{tbl}", f"{dry['counts'][tbl]:,} dòng")
        ptabs = st.tabs(["cdm.person", "cdm.condition_occurrence", "cdm.measurement", "cdm.drug_exposure", "SQL biên dịch"])
        for t_idx, tbl in enumerate(("person", "condition_occurrence", "measurement", "drug_exposure")):
            with ptabs[t_idx]:
                st.dataframe(dry["previews"][tbl], hide_index=True, use_container_width=True)
        with ptabs[-1]:
            st.code(dry["compiled_sql"], language="sql")

    # ---- Bước 4: Xác nhận & Nạp vào cdm.* --------------------------------------
    st.subheader("4. Xác nhận & Nạp vào 4 bảng OMOP CDM")
    reviewer = st.text_input("Người duyệt mapping", value="steward01", key="cdm_harmonizer_reviewer")
    if apply_col.button(
        "Xác nhận & Nạp vào OMOP CDM",
        type="primary",
        disabled=bool(val_errors) or not reviewer.strip(),
        use_container_width=True,
    ):
        try:
            with st.spinner("Đang biên dịch SQL và nạp dữ liệu vào 4 bảng cdm.*..."):
                from hf_omop_demo.bronze_etl import normalize_from_mapping

                cdm_counts = normalize_from_mapping(edited_spec, engine=engine, reviewer=reviewer.strip())
        except Exception as exc:
            ing["silver_ready"] = False
            ing["silver_error"] = str(exc)
            report(f"Lỗi nạp OMOP CDM: {exc}")
            st.error(f"Nạp OMOP CDM thất bại: {exc}")
        else:
            ing["silver_ready"] = True
            ing.pop("silver_error", None)
            ing["cdm_counts"] = cdm_counts
            st.session_state["cdm_mapping_spec"] = edited_spec
            st.session_state.pop("cdm_dataset_pending", None)
            report(f"Đã nạp OMOP CDM từ mapping đã duyệt ({sum(cdm_counts.values()):,} dòng tổng).")

    if ing and ing.get("silver_ready") and ing.get("cdm_counts"):
        st.success("Bốn bảng OMOP CDM đã sẵn sàng. Chuyển sang Màn hình chính để chạy kiểm tra chất lượng & phát hành Gold.")
        st.dataframe(pd.DataFrame(ing["cdm_counts"].items(), columns=["Bảng OMOP", "Số dòng"]), hide_index=True)


def _spec_from_editor(base_spec: MappingSpec, edited_df: pd.DataFrame) -> MappingSpec:
    orig_by_col = {m.source_column: m for m in base_spec.mappings}
    updated_mappings: list[ColumnMapping] = []
    for row in edited_df.itertuples(index=False):
        orig = orig_by_col[row.source_column]
        slot = str(row.semantic_slot)
        spec = SLOT_BY_NAME[slot]
        unit = str(row.unit).strip() or None
        dfmt = str(row.date_format).strip() or None
        gmap = str(row.gender_map).strip() or None
        changed = (
            slot != orig.semantic_slot
            or unit != orig.unit
            or dfmt != orig.date_format
            or gmap != orig.gender_map
        )
        updated_mappings.append(
            orig.model_copy(
                update={
                    "semantic_slot": slot,
                    "target_table": spec.target_table,
                    "unit": unit if spec.is_measurement else None,
                    "date_format": dfmt if spec.is_date else None,
                    "gender_map": gmap if slot == "gender" else None,
                    "decided_by": "human" if changed else orig.decided_by,
                    "needs_review": False if changed else bool(row.needs_review),
                }
            )
        )
    return base_spec.model_copy(update={"mappings": updated_mappings})


def _render_legacy_three_hospitals(*, report):
    errors = ERRORS
    prefix = ""
    config = st.session_state.get("generation_config", {})
    saved_rates = config.get("rates", gen.ERROR_RATES)
    for k, _, _ in errors:
        st.session_state.setdefault(f"{prefix}use_{k}", k in saved_rates)
        st.session_state.setdefault(f"{prefix}rate_{k}", round(saved_rates.get(k, gen.ERROR_RATES[k]) * 100, 1))

    st.caption("Mô phỏng 3 bệnh viện gửi dữ liệu suy tim theo 3 quy ước khác nhau về kho Bronze. "
               "Chọn loại lỗi cần chèn để pipeline phía sau phát hiện và sửa.")

    st.subheader("1. Cấu hình")
    c1, c2, c3 = st.columns([2, 2, 3])
    n = c1.number_input("Số bản ghi gốc", min_value=1_000, max_value=200_000, value=config.get("n", 1_000), step=1_000)
    rand_seed = c3.checkbox("Dùng seed ngẫu nhiên mỗi lần sinh", value=config.get("random_seed", False))
    seed = c2.number_input("Seed", min_value=0, max_value=2**31 - 1, value=config.get("seed", 42), step=1, disabled=rand_seed)

    st.subheader("2. Chọn lỗi cần chèn")
    b1, b2, b3, _ = st.columns([1, 1, 1, 4])
    b1.button("Chọn tất cả", on_click=set_all, args=(prefix, True), use_container_width=True)
    b2.button("Bỏ chọn tất cả", on_click=set_all, args=(prefix, False), use_container_width=True)
    b3.button("Về mặc định", on_click=reset_rates, args=(prefix,), use_container_width=True)

    rates = {}
    for k, name, desc in errors:
        r1, r2, r3, r4 = st.columns([3, 5, 2, 2])
        use = r1.checkbox(name, key=f"{prefix}use_{k}")
        r2.caption(desc)
        pct = r3.number_input(f"Tỷ lệ {name}", min_value=0.0, max_value=30.0, step=0.1, format="%.1f",
                              key=f"{prefix}rate_{k}", disabled=not use, label_visibility="collapsed")
        if use and pct > 0:
            rates[k] = pct_to_rate(pct)
        r4.write(f"~{int(n * rates[k]):,}" if k in rates else "không chèn")

    st.session_state["generation_config"] = {"n": int(n), "seed": int(seed), "random_seed": rand_seed, "rates": rates}
    if st.button("Sinh dữ liệu", type="primary"):
        generate(cdm=False, report=report)

    ds = st.session_state.get("ds")
    if ds is None:
        return

    st.subheader("4. Gửi Bronze và chuẩn hóa Silver")
    if st.button("Gửi và chuẩn hóa", type="primary"):
        send(cdm=False, report=report)

    result = st.session_state.get("ingestion_result")
    if not result:
        return
    st.success(f"Bronze đã nạp {sum(result['counts'][f'bronze.{key}'] for key, *_ in HOSPITALS):,} dòng.")
    if result.get("silver_ready"):
        st.success("Silver sẵn sàng. Mở tab Phát hiện và xử lý lỗi.")


def generate(*, cdm, report):
    prefix = "cdm_" if cdm else ""
    config = st.session_state.get(f"{prefix}generation_config", {})
    n, seed = config.get("n", 1000), config.get("seed", 42)
    if config.get("random_seed"):
        seed = random.randint(0, 2**31 - 1)
    rates = config.get("rates", gen.ERROR_RATES)
    report(f"Bắt đầu sinh dữ liệu · seed {seed}.")
    start = time.monotonic()
    try:
        with st.spinner(f"Đang sinh {n:,} bản ghi..."):
            if cdm:
                preset = config.get("preset", "unseen_vn_abbrev")
                res = build_single_source_dataset(n, seed, rates, preset=preset, on_progress=report)
                st.session_state["cdm_dataset"] = dict(
                    mode="synthetic",
                    source_name=f"synth_{preset}_seed{seed}.csv",
                    preset=preset,
                    df=res["df"],
                    truth=res["truth"],
                    clean=res["clean"],
                    n=n,
                    seed=seed,
                    rates=dict(rates),
                    n_dup=len(res["dup"]),
                    seconds=time.monotonic() - start,
                    ground_truth_mapping=res["ground_truth_mapping"],
                )
                st.session_state["cdm_dataset_pending"] = True
                report(f"Đã chuẩn bị 1 nguồn giả lập ({preset}, {len(res['df']):,} dòng x {len(res['df'].columns)} cột).")
                return

            files, truth, clean, dup = gen.build_dataset(n, seed, rates, cdm=False, on_progress=report)
    except Exception as exc:
        report(f"Lỗi sinh dữ liệu: {exc}")
        st.error(f"Sinh dữ liệu thất bại: {exc}")
    else:
        st.session_state["ds"] = dict(
            files=files, truth=truth, clean=clean, n=n, seed=seed, rates=dict(rates),
            n_dup=len(dup), seconds=time.monotonic() - start,
        )
        report("Đã chuẩn bị dữ liệu nguồn cho ba bệnh viện.")


def ingest_single_to_bronze(*, report):
    dataset = st.session_state.get("cdm_dataset")
    if dataset is None:
        return None
    report("Bắt đầu nạp nguồn đơn vào bronze.raw_source.")
    engine = get_engine()
    try:
        with st.spinner("Đang nạp dữ liệu vào bronze.raw_source..."):
            upload_info = load_single_source_dataframe(
                dataset["df"],
                dataset.get("source_name", "raw_source.csv"),
                engine=engine,
                truth=dataset.get("truth"),
                clean=dataset.get("clean"),
            )
            profile = profile_bronze_table(
                engine,
                table=upload_info["source_table"],
                source_name=upload_info["source_name"],
            )
    except Exception as exc:
        report(f"Lỗi nạp Bronze: {exc}")
        st.error(f"Nạp Bronze thất bại: {exc}")
        return None

    for key in ("cdm_run", "cdm_mapping_spec", "cdm_dry_run"):
        st.session_state.pop(key, None)
    st.session_state["cdm_bronze_profile"] = profile
    st.session_state["cdm_ingestion"] = {"upload": upload_info, "silver_ready": False}
    report(f"Đã nạp {upload_info['row_count']:,} dòng vào bronze.raw_source và phân tích profile {len(profile.columns)} cột.")
    return upload_info


def send(*, cdm, report, auto_harmonize: bool = True):
    if cdm:
        upload_info = ingest_single_to_bronze(report=report)
        if not upload_info:
            return False
        result = st.session_state["cdm_ingestion"]
        if not auto_harmonize:
            return True
        try:
            with st.spinner("Harmonization Agent đang ánh xạ và nạp OMOP CDM..."):
                from hf_omop_demo.bronze_etl import normalize_from_mapping

                profile = st.session_state["cdm_bronze_profile"]
                orch = create_orchestrator_from_env()
                mode = os.getenv("HARMONIZER_MODE", "hybrid")
                spec = orch.propose_mapping(profile, mode=mode, source_table="bronze.raw_source")  # type: ignore[arg-type]
                st.session_state["cdm_mapping_spec"] = spec
                result["cdm_counts"] = normalize_from_mapping(spec, engine=get_engine(), reviewer="auto_demo")
        except Exception as exc:
            result["silver_error"] = str(exc)
            result["silver_ready"] = False
            report(f"Lỗi chuẩn hóa tự động: {exc}")
            st.error(f"Chuẩn hóa thất bại: {exc}")
            return False
        else:
            result.pop("silver_error", None)
            result["silver_ready"] = True
            st.session_state.pop("cdm_dataset_pending", None)
            report(
                f"Harmonizer ({spec.metrics.mode}) hoàn tất: System-1={spec.metrics.system1_resolved}, "
                f"LLM={spec.metrics.escalated_to_llm} -> đã nạp 4 bảng OMOP."
            )
            return True

    dataset = st.session_state.get("ds")
    if dataset is None:
        return False
    report("Bắt đầu nạp dữ liệu vào Bronze.")
    try:
        with st.spinner("Đang nạp dữ liệu vào Bronze..."):
            with tempfile.TemporaryDirectory() as folder:
                gen.write_dataset(dataset["files"], dataset["truth"], dataset["clean"], folder)
                counts = lb.load_all(folder)
    except Exception as exc:
        report(f"Lỗi nạp Bronze: {exc}")
        st.error(f"Nạp Bronze thất bại: {exc}")
        return False

    total = sum(counts[f"bronze.{key}"] for key, *_ in HOSPITALS)
    report(f"Đã nạp {total:,} dòng vào Bronze.")
    for key in ("detection_run", "gold_gate", "gold_notice", "review_notice",
                "gold_check_attempt", "gold_check_error", "gold_checked_at"):
        st.session_state.pop(key, None)
    result = {"counts": counts}
    st.session_state["ingestion_result"] = result
    normalize(result, cdm=False, report=report)
    return result["silver_ready"]


def normalize(result, *, cdm=False, report=None):
    report = report or (lambda message: None)
    result["silver_ready"] = False
    report("Bắt đầu chuẩn hóa sang Silver.")
    with st.spinner("Đang chuẩn hóa Silver..."):
        try:
            demo.reset_downstream("demo-ui")
            step = demo.run_step("silver")
            if not step["ok"]:
                raise RuntimeError(step["output"][-1500:])
        except Exception as exc:
            result["silver_error"] = str(exc)
            report(f"Lỗi chuẩn hóa: {exc}")
        else:
            result.pop("silver_error", None)
            result["silver_ready"] = True
            report("Silver đã sẵn sàng.")
