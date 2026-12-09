"""4-step Ingestion & Harmonization Wizard page for OMOP CDM 5.4."""
from __future__ import annotations

import os, random, time
from typing import Any

import pandas as pd
import streamlit as st

from agent.harmonizer.catalog import ALL_ALLOWED_UNITS, ALL_SLOT_NAMES, DATE_FORMAT_CHOICES, GENDER_MAP_PRESETS, SLOT_BY_NAME
from agent.harmonizer.models import ColumnMapping, ColumnProfile, MappingSpec, TableProfile
from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import dry_run_preview, get_bronze_columns, validate_mapping_spec
from apps.components.db import database_engine
from apps.components.state import INGEST_STEP_KEY, LAST_GT_ACCURACY_KEY, TRIGGER_DQ_KEY
from apps.components.ui_style import st_stretch_kwargs
from generator import generate as gen
from generator.single_source import SCHEMA_PRESETS, build_single_source_dataset
from hf_omop_demo.source_loader import load_single_source_dataframe, read_uploaded_file
from hf_omop_demo.ui_backend import log_event

CDM_ERRORS = [
    ("missing", "Thiếu kết quả đo", "Giữ bản ghi LVEF hoặc NT-proBNP, bỏ kết quả số"),
    ("range", "Ngoài khoảng nguồn", "LVEF vượt khoảng tham chiếu trên bản ghi giả lập"),
    ("unit", "Đơn vị chưa ánh xạ", "Gán đơn vị nguồn chưa có mapping cho creatinine"),
    ("temporal", "Sai thời gian sự kiện", "Ngày kết thúc chẩn đoán hoặc thuốc trước ngày bắt đầu"),
    ("coding", "Concept ID âm", "Gán ID âm cho chẩn đoán để kiểm tra luật concept ID"),
    ("outlier", "Ngoại lệ kỳ hiện tại", "NT-proBNP và nhịp tim cao cùng LVEF thấp"),
    ("duplicate", "Trùng lặp", "Sao chép một sự kiện sang mã nguồn mới"),
]
_WIZARD_STEPS = [(1, "1. Nguồn dữ liệu"), (2, "2. Bronze & Profile"), (3, "3. Mapping Agent"), (4, "4. Dry-run & Nạp CDM")]
_BRONZE_KEYS = ("cdm_mapping_spec", "cdm_raw_mapping_spec", "cdm_edited_mapping_spec", "cdm_mapping_editor", "cdm_dry_run", "cdm_run", LAST_GT_ACCURACY_KEY)

def _safe_log(engine: Any, msg: str, *, level: str = "INFO", source: str = "ingest") -> None:
    try:
        log_event(engine, msg, level=level, source=source)
    except Exception:
        pass

def _clean_opt(val: Any) -> str | None:
    return None if (val is None or (isinstance(val, float) and pd.isna(val))) else (str(val).strip() or None)

def _clear_downstream(include_bronze: bool) -> None:
    for k in (("cdm_bronze_profile",) if include_bronze else ()) + _BRONZE_KEYS:
        st.session_state.pop(k, None)

def _avail_cols(engine: Any, spec: MappingSpec, profile: TableProfile | None) -> list[str]:
    try:
        if cols := get_bronze_columns(engine, spec.source_table):
            return cols
    except Exception:
        pass
    return [c.name for c in profile.columns] if profile is not None else [m.source_column for m in spec.mappings]

def _commit_edited_spec() -> None:
    if (edited := st.session_state.get("cdm_edited_mapping_spec")) is not None:
        prev = st.session_state.get("cdm_mapping_spec")
        if prev is not None and edited.model_dump() != prev.model_dump():
            st.session_state.pop("cdm_dry_run", None)
        st.session_state["cdm_mapping_spec"] = edited


def _spec_from_editor(base: MappingSpec, edited_df: pd.DataFrame) -> MappingSpec:
    orig_map = {m.source_column: m for m in base.mappings}
    updated: list[ColumnMapping] = []
    for r in edited_df.itertuples(index=False):
        orig, slot = orig_map[r.source_column], str(r.semantic_slot)
        ss = SLOT_BY_NAME[slot]
        u, d, g = (_clean_opt(r.unit) if ss.is_measurement else None), (_clean_opt(r.date_format) if ss.is_date else None), (_clean_opt(r.gender_map) if slot == "gender" else None)
        chg = slot != orig.semantic_slot or u != orig.unit or d != orig.date_format or g != orig.gender_map
        updated.append(orig.model_copy(update={"semantic_slot": slot, "target_table": ss.target_table, "unit": u, "date_format": d, "gender_map": g, "decided_by": "human" if chg else orig.decided_by, "needs_review": False if chg else bool(r.needs_review)}))
    return base.model_copy(update={"mappings": updated})


def _summarize_pattern(col: ColumnProfile) -> str:
    r, ns = col.regex_rates or {}, col.numeric_stats or {}
    if r.get("date_ymd", 0.0) >= 0.6: return "date (YYYY-MM-DD)"
    if r.get("date_slash", 0.0) >= 0.6: return "date (MM/DD/YYYY)" if r.get("date_mdy_only", 0.0) > r.get("date_dmy_only", 0.0) else "date (DD/MM/YYYY)"
    if r.get("icd10", 0.0) >= 0.5: return f"ICD-10 ({r['icd10']:.0%})"
    if r.get("unit_token", 0.0) >= 0.5: return f"unit token ({r['unit_token']:.0%})"
    if r.get("year_4d", 0.0) >= 0.8: return "4-digit year"
    if all(ns.get(k) is not None for k in ("min", "median", "max")): return f"{ns['min']:.2g} .. {ns['max']:.2g} (med {ns['median']:.2g})"
    return col.inferred_dtype


def _eval_gt(spec: MappingSpec, gt_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    total = slot_ok = full_ok = 0
    s_err, a_err = [], []
    for m in spec.mappings:
        if m.source_column not in gt_map:
            continue
        gt, total = gt_map[m.source_column], total + 1
        e_s, e_u, e_d, e_g = gt.get("semantic_slot"), _clean_opt(gt.get("unit")), _clean_opt(gt.get("date_format")), _clean_opt(gt.get("gender_map"))
        p_u, p_d, p_g = _clean_opt(m.unit), _clean_opt(m.date_format), _clean_opt(m.gender_map)
        is_s, is_f = m.semantic_slot == e_s, (m.semantic_slot == e_s and p_u == e_u and p_d == e_d and p_g == e_g)
        slot_ok, full_ok = slot_ok + int(is_s), full_ok + int(is_f)
        if not is_f:
            (s_err if not is_s else a_err).append({"Cột nguồn": m.source_column, "Slot dự đoán": m.semantic_slot, "Slot chuẩn (GT)": e_s, "Đơn vị (Dự đoán / GT)": f"{p_u or '-'} / {e_u or '-'}", "Ngày (Dự đoán / GT)": f"{p_d or '-'} / {e_d or '-'}", "Giới tính (Dự đoán / GT)": f"{p_g or '-'} / {e_g or '-'}", "Quyết định bởi": m.decided_by})
    return {"total": total, "slot_matched": slot_ok, "slot_accuracy": slot_ok / total if total else 0.0, "full_matched": full_ok, "full_accuracy": full_ok / total if total else 0.0, "slot_mismatches": s_err, "all_mismatches": [*s_err, *a_err]}


def _nav_row(back_step: int | None, next_step: int | None, next_label: str = "", next_disabled: bool = False, commit: bool = False) -> None:
    stretch = st_stretch_kwargs()
    st.divider()
    c_back, _, c_next = st.columns([2, 3, 3])
    for btn_ok, target in ((back_step is not None and c_back.button("← Quay lại", **stretch), back_step), (next_step is not None and c_next.button(next_label, type="primary", disabled=next_disabled, **stretch), next_step)):
        if btn_ok and target is not None:
            if commit:
                _commit_edited_spec()
            st.session_state[INGEST_STEP_KEY] = target
            st.rerun()


def _render_step1(engine: Any) -> None:
    stretch = st_stretch_kwargs()
    st.subheader("Bước 1: Chọn hoặc sinh nguồn dữ liệu")
    cfg = st.session_state.get("cdm_generation_config", {})
    saved_rates = cfg.get("rates", gen.ERROR_RATES)
    for k, _, _ in CDM_ERRORS:
        st.session_state.setdefault(f"cdm_use_{k}", k in saved_rates)
        st.session_state.setdefault(f"cdm_rate_{k}", round(saved_rates.get(k, gen.ERROR_RATES[k]) * 100.0, 1))

    tab_up, tab_pre = st.tabs(["Upload file (CSV / JSONL)", "Sinh nguồn giả lập (Preset)"])
    with tab_up:
        up = st.file_uploader("Tải lên 1 bảng phẳng (.csv hoặc .jsonl / .ndjson)", type=["csv", "jsonl", "ndjson"], key="cdm_uploaded_file")
        if up is not None and st.session_state.get("cdm_upload_token") != (tok := f"{up.name}:{up.size}"):
            try:
                df_up = read_uploaded_file(up.getvalue(), up.name)
            except Exception as exc:
                _safe_log(engine, f"Lỗi đọc file upload '{up.name}': {exc}", level="ERROR")
                st.error(f"Không đọc được file {up.name}: {exc}")
            else:
                st.session_state.update({"cdm_upload_token": tok, "cdm_dataset_pending": True, "cdm_dataset": {"mode": "upload", "source_name": up.name, "preset": "uploaded", "df": df_up, "truth": None, "clean": None, "n": len(df_up), "n_dup": 0, "seed": None, "rates": {}, "seconds": 0.0, "ground_truth_mapping": None}})
                _clear_downstream(include_bronze=True)
                _safe_log(engine, f"Đã đọc file nguồn '{up.name}' ({len(df_up):,} dòng x {len(df_up.columns)} cột).")
                st.rerun()

    with tab_pre:
        pkeys, dp = list(SCHEMA_PRESETS.keys()), cfg.get("preset", "unseen_vn_abbrev")
        preset = st.selectbox("Cấu trúc schema bệnh viện giả lập", pkeys, index=pkeys.index(dp) if dp in pkeys else pkeys.index("unseen_vn_abbrev"), format_func=lambda k: SCHEMA_PRESETS[k]["label"], key="cdm_preset_choice")
        c1, c2, c3 = st.columns([2, 2, 3])
        n = int(c1.number_input("Số bản ghi gốc", min_value=1_000, max_value=200_000, value=int(cfg.get("n", 1_000)), step=1_000, help="Chưa tính các bản ghi trùng lặp được thêm vào."))
        rand_seed = c3.checkbox("Dùng seed ngẫu nhiên mỗi lần sinh", value=bool(cfg.get("random_seed", False)))
        seed = int(c2.number_input("Seed", min_value=0, max_value=2**31 - 1, value=int(cfg.get("seed", 42)), step=1, disabled=rand_seed))

        with st.expander("Nâng cao: Cấu hình lỗi tiêm vào nguồn giả lập", expanded=False):
            b1, b2, b3, _ = st.columns([1, 1, 1, 4])
            b1.button("Chọn tất cả", on_click=lambda: [st.session_state.__setitem__(f"cdm_use_{k}", True) for k in gen.ERROR_RATES], **stretch)
            b2.button("Bỏ chọn tất cả", on_click=lambda: [st.session_state.__setitem__(f"cdm_use_{k}", False) for k in gen.ERROR_RATES], **stretch)
            b3.button("Về mặc định", on_click=lambda: [(st.session_state.__setitem__(f"cdm_rate_{k}", round(r * 100.0, 1)), st.session_state.__setitem__(f"cdm_use_{k}", True)) for k, r in gen.ERROR_RATES.items()], **stretch)
            rates: dict[str, float] = {}
            for k, name, desc in CDM_ERRORS:
                r1, r2, r3, r4 = st.columns([3, 5, 2, 2])
                use = r1.checkbox(name, key=f"cdm_use_{k}")
                r2.caption(desc)
                pct = r3.number_input(f"Tỷ lệ {name}", min_value=0.0, max_value=30.0, step=0.1, format="%.1f", key=f"cdm_rate_{k}", disabled=not use, label_visibility="collapsed")
                if use and pct > 0:
                    rates[k] = round(float(pct), 1) / 100.0
                r4.write(f"~{int(n * rates[k]):,}" if k in rates else "không tiêm")

        st.session_state["cdm_generation_config"] = {"n": n, "seed": seed, "random_seed": rand_seed, "rates": rates, "preset": preset}
        g_col, clr_col, _ = st.columns([2, 2, 4])
        if g_col.button("Sinh nguồn dữ liệu", type="primary", **stretch):
            use_seed, t0 = (random.randint(0, 2**31 - 1) if rand_seed else seed), time.monotonic()
            try:
                with st.spinner(f"Đang sinh {n:,} bản ghi theo preset '{preset}'..."):
                    res = build_single_source_dataset(n, use_seed, rates, preset=preset)
            except Exception as exc:
                _safe_log(engine, f"Lỗi sinh dữ liệu giả lập ({preset}): {exc}", level="ERROR")
                st.error(f"Sinh dữ liệu thất bại: {exc}")
            else:
                src = f"synth_{preset}_seed{use_seed}.csv"
                st.session_state.update({"cdm_dataset_pending": True, "cdm_dataset": {"mode": "synthetic", "source_name": src, "preset": preset, "df": res["df"], "truth": res["truth"], "clean": res["clean"], "n": n, "seed": use_seed, "rates": dict(rates), "n_dup": len(res["dup"]), "seconds": time.monotonic() - t0, "ground_truth_mapping": res["ground_truth_mapping"]}})
                _clear_downstream(include_bronze=True)
                _safe_log(engine, f"Đã sinh nguồn giả lập '{src}' ({len(res['df']):,} dòng x {len(res['df'].columns)} cột, {len(res['truth']):,} lỗi tiêm).")
                st.rerun()
        if clr_col.button("Xóa xem trước", disabled="cdm_dataset" not in st.session_state, **stretch):
            for k in ("cdm_dataset", "cdm_dataset_pending", "cdm_upload_token"):
                st.session_state.pop(k, None)
            _clear_downstream(include_bronze=True)
            _safe_log(engine, "Đã xóa nguồn dữ liệu xem trước.")
            st.rerun()

    if (ds := st.session_state.get("cdm_dataset")) is None:
        st.info("Hãy tải lên file CSV/JSONL hoặc sinh nguồn giả lập theo preset để bắt đầu.")
        return
    df_src = ds["df"]
    st.divider()
    for col, (lbl, val) in zip(st.columns(4), [("Tên nguồn", ds.get("source_name", ds["preset"])), ("Tổng dòng", f"{len(df_src):,}"), ("Số cột", str(len(df_src.columns))), ("Lỗi tiêm GT", f"{len(ds['truth']):,}" if ds.get("truth") is not None else "N/A (upload)")]):
        col.metric(lbl, val)
    st.expander("Xem trước 25 dòng dữ liệu nguồn thô", expanded=False).dataframe(df_src.head(25), hide_index=True, **stretch)
    _nav_row(None, 2, "Tiếp theo: Nạp Bronze →")


def _render_step2(engine: Any) -> None:
    stretch = st_stretch_kwargs()
    st.subheader("Bước 2: Nạp Bronze & Phân tích Profile")
    if (ds := st.session_state.get("cdm_dataset")) is None:
        st.warning("Chưa có nguồn dữ liệu. Vui lòng quay lại Bước 1.")
        return
    df_src, src_name = ds["df"], ds.get("source_name", "raw_source.csv")
    st.info(f"Nguồn đang chờ nạp: **{src_name}** ({len(df_src):,} dòng x {len(df_src.columns)} cột, chế độ: `{ds.get('mode', 'unknown')}`).")
    if st.button("Nạp vào bronze.raw_source & Phân tích Profile", type="primary"):
        try:
            with st.spinner("Đang nạp dữ liệu vào bronze.raw_source và phân tích phân bố cột..."):
                up = load_single_source_dataframe(df_src, src_name, engine=engine, truth=ds.get("truth"), clean=ds.get("clean"))
                prof = profile_bronze_table(engine, table=up["source_table"], source_name=up["source_name"])
        except Exception as exc:
            _safe_log(engine, f"Lỗi nạp Bronze / Profile: {exc}", level="ERROR")
            st.error(f"Nạp Bronze thất bại: {exc}")
        else:
            _clear_downstream(include_bronze=False)
            st.session_state.update({"cdm_bronze_profile": prof, "cdm_ingestion": {"upload": up, "silver_ready": False}})
            _safe_log(engine, f"Đã nạp {up['row_count']:,} dòng vào {up['source_table']} và phân tích profile {len(prof.columns)} cột.")
            st.rerun()
    if (prof := st.session_state.get("cdm_bronze_profile")) is not None:
        u = (st.session_state.get("cdm_ingestion") or {}).get("upload")
        st.success(f"Đã nạp `{u['source_name']}` vào `{u['source_table']}` ({u['row_count']:,} dòng x {u['column_count']} cột; mẫu profile: {prof.sample_size:,} dòng)." if u else f"Đã phân tích profile `{prof.source_name}` ({prof.row_count:,} dòng, {len(prof.columns)} cột).")
        prof_df = pd.DataFrame([{"Tên cột": c.name, "Kiểu suy luận": c.inferred_dtype, "Mẫu / Phân bố": _summarize_pattern(c), "Tỷ lệ Null": round(c.null_rate * 100.0, 1), "Giá trị duy nhất": c.unique_count, "Giá trị mẫu": ", ".join((c.top_values or c.sample_values)[:4])} for c in prof.columns])
        st.dataframe(prof_df, hide_index=True, column_config={"Tỷ lệ Null": st.column_config.NumberColumn("Tỷ lệ Null (%)", format="%.1f%%")}, **stretch)
    _nav_row(1, 3, "Tiếp theo: Mapping Agent →", next_disabled=st.session_state.get("cdm_bronze_profile") is None)


def _render_step3(engine: Any) -> None:
    stretch = st_stretch_kwargs()
    st.subheader("Bước 3: Harmonization Agent & Duyệt ánh xạ (HITL)")
    if (prof := st.session_state.get("cdm_bronze_profile")) is None:
        st.warning("Chưa có profile Bronze. Vui lòng hoàn thành Bước 2 trước.")
        return

    modes, env_m = ["hybrid", "decision_only", "llm_only", "heuristic"], os.getenv("HARMONIZER_MODE", "hybrid")
    c_l, c_r = st.columns([3, 2], vertical_alignment="bottom")
    mode = c_l.selectbox("Chế độ Agent", modes, index=modes.index(env_m) if env_m in modes else 0, key="cdm_agent_mode")
    run_clicked = c_r.button("Phân tích & Đề xuất Mapping", type="primary", **stretch)
    with st.expander("Nâng cao: Backend & Model (mặc định đọc từ .env)", expanded=False):
        a1, a2, a3 = st.columns(3)
        dec_opts, dec_def = ["heuristic", "liquid_api", "kaggle_http", "jev_api"], os.getenv("DECISION_BACKEND", "heuristic")
        dec_b = a1.selectbox("System-1 Decision Backend", dec_opts, index=dec_opts.index(dec_def) if dec_def in dec_opts else 0, key="cdm_dec_backend")
        llm_opts, llm_def = ["google_ai_studio", "openai_compatible", "none"], os.getenv("LLM_BACKEND", "google_ai_studio")
        llm_b = a2.selectbox("System-2 LLM Fallback", llm_opts, index=llm_opts.index(llm_def) if llm_def in llm_opts else 0, key="cdm_llm_backend")
        llm_m = a3.text_input("Model System-2", value=os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"), key="cdm_llm_model")
        u1, u2 = st.columns([3, 2])
        is_api = dec_b in ("liquid_api", "jev_api")
        dec_url = u1.text_input("Endpoint URL", value=(os.getenv("DECISION_API_URL") or ("https://api.liquid.ai/decisions/v1/systemone" if is_api else "")), disabled=(dec_b == "heuristic"), key="cdm_dec_url")
        dec_mod = u2.text_input("Model System-1", value=(os.getenv("DECISION_MODEL") or ("d1.2" if is_api else "LiquidAI/d1-2B")), disabled=(dec_b == "heuristic"), key="cdm_dec_model")
        k1, k2 = st.columns(2)
        dec_key_in = k1.text_input("System-1 API Key (tùy chọn)", value="", type="password", placeholder="Đang dùng .env" if os.getenv("DECISION_API_KEY", "").strip() else "Chưa đặt trong .env", disabled=(dec_b == "heuristic"), key="cdm_dec_api_key")
        llm_env_set = bool(os.getenv("GOOGLE_AI_STUDIO_API_KEY", "").strip() if llm_b == "google_ai_studio" else os.getenv("LLM_API_KEY", "").strip())
        llm_key_in = k2.text_input("System-2 LLM API Key (tùy chọn)", value="", type="password", placeholder="Đang dùng .env" if llm_env_set else "Chưa đặt trong .env", disabled=(llm_b == "none"), key="cdm_llm_api_key")
        st.caption("API key nhập ở đây chỉ giữ tạm trong phiên trình duyệt (RAM), không ghi ra đĩa hay Git.")

    if run_clicked:
        try:
            with st.spinner("Harmonization Agent đang phân tích phân bố cột và suy luận ánh xạ OMOP..."):
                orch = create_orchestrator_from_env(
                    decision_backend_name=dec_b,
                    decision_api_url=(dec_url.strip() or None) if dec_b != "heuristic" else None,
                    decision_api_key=(dec_key_in.strip() or None) if dec_b != "heuristic" else None,
                    decision_model=(dec_mod.strip() or None) if dec_b != "heuristic" else None,
                    llm_backend_name=llm_b,
                    llm_api_key=(llm_key_in.strip() or None) if llm_b != "none" else None,
                    llm_model=llm_m.strip() or None,
                )
                spec = orch.propose_mapping(prof, mode=mode, source_table="bronze.raw_source")  # type: ignore[arg-type]
        except Exception as exc:
            _safe_log(engine, f"Lỗi Harmonization Agent: {exc}", level="ERROR", source="harmonizer")
            st.error(f"Phân tích mapping thất bại: {exc}")
        else:
            st.session_state["cdm_mapping_spec"] = st.session_state["cdm_raw_mapping_spec"] = spec
            for k in ("cdm_edited_mapping_spec", "cdm_mapping_editor", "cdm_dry_run"):
                st.session_state.pop(k, None)
            _safe_log(engine, f"Agent ({spec.metrics.mode}) đề xuất {spec.metrics.total_columns} cột: System-1={spec.metrics.system1_resolved}, LLM={spec.metrics.escalated_to_llm} ({spec.metrics.latency_ms:.0f} ms, {spec.metrics.input_tokens:,} tokens).", source="harmonizer")
            st.rerun()

    if (spec := st.session_state.get("cdm_mapping_spec")) is None:
        st.info("Nhấn **Phân tích & Đề xuất Mapping** để Harmonization Agent sinh ánh xạ sang OMOP CDM.")
        _nav_row(2, None)
        return

    met = spec.metrics
    for col, (lbl, val) in zip(st.columns(5), [("Tổng cột", met.total_columns), ("System-1 xử lý", met.system1_resolved), ("Escalate LLM", f"{met.escalated_to_llm} ({met.escalation_rate:.0%})"), ("Thời gian", f"{met.latency_ms:.0f} ms"), ("Input tokens", f"{met.input_tokens:,}")]):
        col.metric(lbl, val)
    gt_box = st.container()
    ed_df = pd.DataFrame([{"status": "✏️ Đã sửa" if m.decided_by == "human" else ("⚠️ Cần duyệt" if m.needs_review else "✓ Tự tin"), "source_column": m.source_column, "semantic_slot": m.semantic_slot, "target_table": m.target_table, "unit": m.unit or "", "date_format": m.date_format or "", "gender_map": m.gender_map or "", "confidence": m.confidence, "margin": m.margin, "decided_by": m.decided_by, "needs_review": m.needs_review, "explanation": m.explanation} for m in spec.mappings])
    st.caption("Kiểm tra và chỉnh tay trực tiếp OMOP Slot, Đơn vị nguồn, Định dạng ngày, Mã hóa giới tính nếu cần trước khi dry-run.")
    cc = st.column_config
    edited_df = st.data_editor(
        ed_df, hide_index=True, key="cdm_mapping_editor", disabled=["status", "source_column", "target_table", "confidence", "margin", "decided_by", "explanation"],
        column_config={"status": cc.TextColumn("Trạng thái"), "source_column": cc.TextColumn("Cột nguồn"), "semantic_slot": cc.SelectboxColumn("OMOP Slot", options=list(ALL_SLOT_NAMES), required=True), "target_table": cc.TextColumn("Bảng đích"), "unit": cc.SelectboxColumn("Đơn vị nguồn", options=["", *ALL_ALLOWED_UNITS]), "date_format": cc.SelectboxColumn("Định dạng ngày", options=["", *DATE_FORMAT_CHOICES]), "gender_map": cc.SelectboxColumn("Mã hóa giới tính", options=["", *GENDER_MAP_PRESETS]), "confidence": cc.NumberColumn("Tin cậy", format="%.3f"), "margin": cc.NumberColumn("Margin", format="%.3f"), "decided_by": cc.TextColumn("Nguồn"), "needs_review": cc.CheckboxColumn("Cần duyệt"), "explanation": cc.TextColumn("Giải thích")},
        **stretch,
    )
    edited_spec = _spec_from_editor(spec, edited_df)
    st.session_state["cdm_edited_mapping_spec"] = edited_spec

    if gt_map := (st.session_state.get("cdm_dataset") or {}).get("ground_truth_mapping"):
        raw_ev, cur_ev = _eval_gt(st.session_state.get("cdm_raw_mapping_spec", spec), gt_map), _eval_gt(edited_spec, gt_map)
        st.session_state[LAST_GT_ACCURACY_KEY] = {"source_name": edited_spec.source_name, "mode": edited_spec.metrics.mode, "total": cur_ev["total"], "matched": cur_ev["slot_matched"], "slot_accuracy": cur_ev["slot_accuracy"], "full_matched": cur_ev["full_matched"], "full_accuracy": cur_ev["full_accuracy"], "raw_matched": raw_ev["slot_matched"], "raw_slot_accuracy": raw_ev["slot_accuracy"], "raw_full_accuracy": raw_ev["full_accuracy"], "mismatched_columns": [r["Cột nguồn"] for r in cur_ev["slot_mismatches"]]}
        with gt_box:
            msg = f"Độ chính xác Slot vs Ground Truth: **{cur_ev['slot_accuracy']*100:.1f}% ({cur_ev['slot_matched']}/{cur_ev['total']})** | Khớp toàn phần: **{cur_ev['full_accuracy']*100:.1f}% ({cur_ev['full_matched']}/{cur_ev['total']})**"
            if cur_ev["slot_matched"] != raw_ev["slot_matched"] or cur_ev["full_matched"] != raw_ev["full_matched"]:
                msg += f" | Gốc Agent: **{raw_ev['slot_accuracy']*100:.1f}% ({raw_ev['slot_matched']}/{raw_ev['total']})**"
            (st.success if cur_ev["full_matched"] == cur_ev["total"] else st.info)(msg)
            if cur_ev["all_mismatches"]:
                st.expander(f"Chi tiết cột lệch so với Ground Truth ({len(cur_ev['all_mismatches'])} cột)", expanded=False).dataframe(pd.DataFrame(cur_ev["all_mismatches"]), hide_index=True, **stretch)
    else:
        st.session_state.pop(LAST_GT_ACCURACY_KEY, None)

    if val_err := validate_mapping_spec(edited_spec, _avail_cols(engine, edited_spec, prof)):
        st.error("Cần sửa các lỗi ánh xạ sau trước khi tiếp tục:\n- " + "\n- ".join(val_err))
    _nav_row(2, 4, "Tiếp theo: Dry-run & Nạp CDM →", next_disabled=bool(val_err), commit=True)


def _render_step4(engine: Any, dashboard_page: Any = None) -> None:
    stretch = st_stretch_kwargs()
    st.subheader("Bước 4: Dry-run & Nạp vào 4 bảng OMOP CDM")
    spec, prof = st.session_state.get("cdm_mapping_spec"), st.session_state.get("cdm_bronze_profile")
    if spec is None or prof is None:
        st.warning("Chưa có ánh xạ hợp lệ. Vui lòng hoàn thành Bước 3 trước.")
        return
    if val_err := validate_mapping_spec(spec, _avail_cols(engine, spec, prof)):
        st.error("Ánh xạ hiện tại còn lỗi cần sửa ở Bước 3:\n- " + "\n- ".join(val_err))
        if st.button("← Quay lại Bước 3 để sửa"):
            st.session_state[INGEST_STEP_KEY] = 3
            st.rerun()
        return

    c_hdr, c_btn = st.columns([4, 2], vertical_alignment="center")
    c_hdr.markdown("**Xem trước kết quả biên dịch trên mẫu 200 dòng (Dry-run)**")
    rerun_dry = c_btn.button("Chạy lại Dry-run", **stretch)
    if rerun_dry or "cdm_dry_run" not in st.session_state:
        try:
            with st.spinner("Đang chạy thử ETL trong giao dịch tạm (không ghi vào cdm.*)..."):
                st.session_state["cdm_dry_run"] = dry_run_preview(engine, spec, sample_rows=200, preview_rows=15)
            if rerun_dry:
                _safe_log(engine, "Đã chạy lại dry-run xem trước 4 bảng OMOP trên mẫu 200 dòng.")
        except Exception as exc:
            st.error(f"Dry-run thất bại: {exc}")

    if dry := st.session_state.get("cdm_dry_run"):
        tables = ("person", "condition_occurrence", "measurement", "drug_exposure")
        for col, tbl in zip(st.columns(4), tables):
            col.metric(f"cdm.{tbl}", f"{dry['counts'][tbl]:,} dòng")
        ptabs = st.tabs([*(f"cdm.{t}" for t in tables), "SQL biên dịch"])
        for t, tbl in zip(ptabs, tables):
            t.dataframe(dry["previews"][tbl], hide_index=True, **stretch)
        ptabs[-1].code(dry["compiled_sql"], language="sql")

    st.divider()
    rev_col, apply_col = st.columns([2, 3], vertical_alignment="bottom")
    reviewer = rev_col.text_input("Người duyệt mapping", value="steward01", key="cdm_harmonizer_reviewer")
    if apply_col.button("Xác nhận & Nạp vào OMOP CDM", type="primary", disabled=not reviewer.strip(), **stretch):
        ing = st.session_state.setdefault("cdm_ingestion", {})
        try:
            with st.spinner("Đang biên dịch SQL và nạp dữ liệu vào 4 bảng cdm.*..."):
                from hf_omop_demo.bronze_etl import normalize_from_mapping

                cdm_counts = normalize_from_mapping(spec, engine=engine, reviewer=reviewer.strip())
        except Exception as exc:
            ing["silver_ready"], ing["silver_error"] = False, str(exc)
            _safe_log(engine, f"Lỗi nạp OMOP CDM: {exc}", level="ERROR")
            st.error(f"Nạp OMOP CDM thất bại: {exc}")
        else:
            ing.update({"silver_ready": True, "cdm_counts": cdm_counts})
            ing.pop("silver_error", None)
            st.session_state.update({"cdm_mapping_spec": spec, TRIGGER_DQ_KEY: True})
            st.session_state.pop("cdm_dataset_pending", None)
            _safe_log(engine, f"Đã nạp OMOP CDM từ mapping duyệt bởi '{reviewer.strip()}' ({sum(cdm_counts.values()):,} dòng tổng).")
            if dashboard_page is not None:
                st.switch_page(dashboard_page)
            st.success("Đã nạp thành công 4 bảng OMOP CDM. Hãy chuyển sang Dashboard để kiểm tra chất lượng & phát hành Gold.")
    if (ing := st.session_state.get("cdm_ingestion")) and ing.get("silver_ready") and ing.get("cdm_counts"):
        st.success("Bốn bảng OMOP CDM đã sẵn sàng.")
        st.dataframe(pd.DataFrame(ing["cdm_counts"].items(), columns=["Bảng OMOP", "Số dòng"]), hide_index=True, **stretch)
    _nav_row(3, None)


def render_ingest(dashboard_page: Any = None) -> None:
    """Render the 4-step Ingestion & Harmonization Wizard page."""
    engine = database_engine()
    spec_cur = st.session_state.get("cdm_edited_mapping_spec") or st.session_state.get("cdm_mapping_spec")
    prof_cur = st.session_state.get("cdm_bronze_profile")
    unlocked = {1: True, 2: st.session_state.get("cdm_dataset") is not None, 3: prof_cur is not None, 4: bool(spec_cur and prof_cur and not validate_mapping_spec(spec_cur, _avail_cols(engine, spec_cur, prof_cur)))}
    step = int(st.session_state.get(INGEST_STEP_KEY, 1))
    step = step if step in (1, 2, 3, 4) else 1
    while step > 1 and not unlocked[step]: step -= 1
    st.session_state[INGEST_STEP_KEY] = step
    st.title("Nạp & Chuẩn hóa Dữ liệu (OMOP CDM 5.4)")
    st.caption("Quy trình 4 bước: chọn nguồn bảng phẳng -> nạp Bronze & profile -> Harmonization Agent & duyệt HITL -> dry-run & nạp 4 bảng OMOP CDM.")
    st.progress(step / 4.0)
    stretch = st_stretch_kwargs()
    for col, (num, label) in zip(st.columns(4), _WIZARD_STEPS):
        lbl = f"✓ {label}" if (num < step and unlocked[num]) else label
        if col.button(lbl, key=f"ingest_wizard_step_btn_{num}", type="primary" if num == step else "secondary", disabled=not unlocked[num], **stretch) and num != step:
            if step == 3:
                _commit_edited_spec()
            st.session_state[INGEST_STEP_KEY] = num
            st.rerun()
    st.divider()
    (_render_step1, _render_step2, _render_step3)[step - 1](engine) if step < 4 else _render_step4(engine, dashboard_page=dashboard_page)
