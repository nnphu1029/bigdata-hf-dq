"""One hospital batch per workspace. Registry writes use V7's guarded operations only."""

import streamlit as st
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from apps.components.db import database_engine
from apps.components.state import DEFAULT_GOLD_THRESHOLD, reset_demo_session
from apps.views import dashboard as dash
from apps.views import ingest
from apps.views import registry_batches as review
from hf_omop_demo import registry_batches as batches
from hf_omop_demo import synthetic_reference as synth
from hf_omop_demo.gold import assess, pending_edits

PAGES = {
    "ingest": ("Nạp & Harmonize", "upload_file", "nap"),
    "dashboard": ("Dashboard", "monitoring", "dashboard"),
    "review": ("Duyệt & Gold", "fact_check", "duyet-va-gold"),
    "benchmark": ("Benchmark", "speed", "benchmark"),
    "registry": ("Quản lý lô", "inventory_2", "quan-ly-lo"),
}
NEW = "new"


def path(page):
    return f"unified_pages/{page}.py"


def choose():
    ss = st.session_state
    ss.v8_bid = ss.v8_choice


def navigate():
    nav = st.navigation(
        [
            st.Page(
                path(key),
                title=title,
                icon=f":material/{icon}:",
                url_path=url,
                default=key == "ingest",
            )
            for key, (title, icon, url) in PAGES.items()
        ]
    )
    if nav.url_path == "benchmark":
        nav.run()
        return
    try:
        reg = database_engine()
        batches.initialize(reg)
        st.html("""<style>
        [data-collapsed="true"] [data-testid="stSidebarUserContent"] {display:none}
        [data-testid="stSidebarUserContent"] {padding:12px 10px 18px}
        [data-testid="stSidebarUserContent"] .stCaption {margin:0}
        .mhflow{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:.4rem;margin:8px 0}
        .mhflow div{border-top:3px solid var(--dq-line);font-size:.86rem;padding:7px 2px}
        .mhflow .done{border-color:#18a595}
        .mhflow .active{border-color:#e3a238;font-weight:700}
        @media(max-width:700px){.mhflow{grid-template-columns:repeat(2,1fr)}}
        </style>""")
        ss = st.session_state
        rows = batches.list_batches(reg)
        by_id = {r["batch_id"]: r for r in rows}
        ss.v8_bid = ss.get("v8_bid", next(iter(by_id), NEW))
        if ss.v8_bid not in by_id and ss.v8_bid != NEW:
            ss.v8_bid = NEW
        if ss.get("v8_bound") != ss.v8_bid:
            reset_demo_session()
            ss.mapping_version = ss.get("mapping_version", 0) + 1
            for key in list(ss):
                if key.startswith(
                    (
                        "dash_",
                        "cdm_mapping_editor_",
                        "review_choice",
                        "review_status",
                        "review_kind",
                        "v8_preview",
                        "cdm_uploaded_file",
                        "v8_template",
                    )
                ):
                    del ss[key]
            ss.v8_bound = ss.v8_bid
        ss.v8_choice = ss.v8_bid
        with st.sidebar:

            def label(k):
                if k == NEW:
                    return "＋ Lô mới"
                return f"{by_id[k]['hospital']} · {k[:8]} · {by_id[k]['filename']}"

            st.selectbox(
                "Chọn lô",
                [NEW, *by_id],
                format_func=label,
                key="v8_choice",
                on_change=choose,
            )
            batch = by_id.get(ss.v8_bid)
            if batch:
                st.caption(review._STATE[batch["state"]])
            st.button("Cập nhật trạng thái", **ingest.st_stretch_kwargs())
            st.html(
                '<div class="dq-db-status"><span class="dq-db-dot dq-db-ok"></span><div>DB đã kết nối<br>OMOP CDM 5.4</div></div>'
            )
        ss.v8_batch = batch
        nav.run()
    except ValueError as exc:
        st.error(str(exc))
    except SQLAlchemyError:
        st.error("Không thể truy vấn lô. Kiểm tra PostgreSQL và cập nhật trạng thái.")


def link(page, text):
    if st.button(text, type="primary", key="goto_" + page):
        st.switch_page(path(page))


def status(reg, batch):
    state = batch["state"]
    st.caption(
        f"Bệnh viện {batch['hospital']} · {batch['filename']} · {batch['batch_id']}"
    )
    if state in ("queued", "dq_queued"):
        st.subheader(review._STATE[state])
        review.panel.watch(batch["batch_id"], state)
        return True
    if state.startswith("failed"):
        st.warning(batch["error"] or review._STATE[state])
        if st.button("Đưa lô vào hàng đợi lại"):
            batches.requeue(reg, batch["batch_id"], expected_run=batch["run_id"])
            st.rerun()
        return True
    return False


def intake(reg):
    ss = st.session_state
    hospital = st.selectbox("Bệnh viện", batches.HOSPITALS, key="v8_hospital")
    ds = ss.get("cdm_dataset")
    step = ss.get("ingest_step", 1) if ds else 1
    wizard(step, {1, 2} if ds else {1})
    with st.container(border=True, key="dq_ingest"):
        if step == 1:
            ingest._render_step1(None, registry=True)
            return
        st.subheader("Bước 2: Nạp Bronze & Phân tích Profile")
        st.write(f"Bệnh viện {hospital} · {ds['source_name']} · {len(ds['df']):,} dòng")
        if st.button("Nạp vào bronze.raw_source & Phân tích Profile", type="primary"):
            if ds["mode"] == "synthetic":
                bid = synth.submit_preview(
                    reg, hospital, ds, ds["seed"], bool(ds["rates"])
                )
            else:
                bid = batches.submit(reg, hospital, ds["source_name"], ds["payload"])
            ss.v8_bid = bid
            ss.v8_truth = (bid, ds.get("ground_truth_mapping"))
            st.rerun()
        ingest._nav_row(1, None)


def wizard(step, enabled):
    st.caption(
        f"Bước {step} / 4 · OMOP CDM 5.4 · Hoàn tất từng bước để mở bước tiếp theo."
    )
    for col, (num, label) in zip(st.columns(4), ingest._WIZARD_STEPS):
        if (
            col.button(
                f"**{'✓' if num < step else num}** {label}",
                key=f"wizard{num}",
                disabled=num not in enabled,
                type="primary" if num == step else "secondary",
                **ingest.st_stretch_kwargs(),
            )
            and num != step
        ):
            st.session_state.ingest_step = num
            st.rerun()


def mapping(db, batch):
    ss = st.session_state
    bid = batch["batch_id"]
    if "cdm_bronze_profile" not in ss:
        ss.cdm_bronze_profile = ingest.profile_bronze_table(
            db, source_name=batch["filename"]
        )
        ss.cdm_mapping_spec = ingest.MappingSpec.model_validate_json(
            batch["mapping_json"]
        )
        ss.cdm_raw_mapping_spec = ss.cdm_mapping_spec
        ss.ingest_step = 2
        truth_bid, truth = ss.get("v8_truth", (None, None))
        if truth_bid == bid and truth:
            ss.cdm_dataset = {"ground_truth_mapping": truth}
    spec = ss.cdm_mapping_spec
    enabled = {2, 3}
    if not ingest.validate_mapping_spec(
        spec, ingest._avail_cols(db, spec, ss.cdm_bronze_profile)
    ):
        enabled.add(4)
    step = ss.get("ingest_step", 2)
    if step not in enabled:
        step = 3
    wizard(step, enabled)
    with st.container(border=True, key="dq_ingest"):
        if step == 2:
            ingest._render_step2(db, registry=True)
        elif step == 3:
            st.caption(
                f"Ánh xạ hiện tại · {spec.metrics.mode}. Chọn chế độ và nhấn Phân tích & Đề xuất Mapping để chạy lại Agent. Đổi lô sẽ bỏ bản nháp chưa duyệt."
            )
            if batch["origin"] == "synthetic":
                if st.button(
                    "Dùng khuôn cột và đơn vị của bộ sinh cho lượt demo",
                    key="template_" + bid,
                ):
                    preset = batch["filename"][6:].rsplit("_", 2)[0]
                    ss.cdm_mapping_spec = synth.preset_mapping(spec, preset)
                    ss.mapping_version += 1
                    ss.pop("cdm_dry_run", None)
                    ss.v8_template = bid
                    st.rerun()
                if ss.get("v8_template") == bid:
                    st.info(
                        "Đang dùng khuôn demo. Phân tích lại bằng Agent để thay khuôn. Không dùng khuôn khi đo hiệu năng."
                    )
            ingest._render_step3(db)
        else:
            ingest._render_step4(db, path("dashboard"), registry_batch=batch)


def dashboard(reg, db, batch):
    bid, run = batch["batch_id"], batch["run_id"]
    receipt = None
    threshold = st.session_state.get("threshold_" + bid, DEFAULT_GOLD_THRESHOLD)
    if batch["state"] == "released":
        receipt = next(r for r in batches.list_releases(reg) if r["batch_id"] == bid)
        threshold = receipt["threshold"]
    overview = dash.get_pipeline_overview(db, threshold=threshold)
    with db.connect() as conn:
        gate = assess(conn, threshold)
        pending = pending_edits(conn, run)
        counts = {"pending": pending, "approved": 0, "accepted_risk": 0, "rejected": 0}
        if conn.exec_driver_sql(
            "SELECT to_regclass('analytics.cdm_proposal')"
        ).scalar():
            counts.update(
                dict(
                    conn.execute(
                        text("""
                SELECT status,count(*) FROM analytics.cdm_proposal p
                WHERE run_id=:r AND to_jsonb(p)->>'ops_json' IS NOT NULL GROUP BY status
            """),
                        {"r": run},
                    ).all()
                )
            )
        overview["proposal_counts"] = {**counts, "total": sum(counts.values())}
        overview["registry_scope"] = True
        overview["registry_pending"] = bool(pending and not receipt)
    if gate and gate["run_id"] != run:
        st.warning("Lượt kiểm định đã thay đổi. Cập nhật trạng thái để tiếp tục.")
        return
    if receipt:
        count = receipt["person_count"]
        total = receipt["total_count"] or overview["cdm_counts"]["person"]
        gate = {
            "published": True,
            "passed": True,
            "eligible": count,
            "total": total,
            "percent": 100 * count / max(total, 1),
        }
    elif pending:
        gate = None
        st.info(f"Còn {pending} phương án cần xử lý trước khi phát hành.")
    elif not gate:
        st.warning("Gold đang khóa. Hoàn tất sửa và kiểm định lại ở Duyệt & Gold.")
    overview.update(
        gold_gate=gate,
        job_status={},
        has_post_dq_changes=bool(not receipt and overview["has_post_dq_changes"]),
    )
    runs = overview["runs"]
    runs = runs[runs["status"] == "COMPLETED"]
    if run not in runs["run_id"].tolist():
        st.warning("Chưa có dữ liệu cho lượt kiểm định này.")
        return
    selected = st.selectbox(
        "Lượt kiểm định",
        list(runs["run_id"]),
        index=list(runs["run_id"]).index(run),
        key="run_" + run,
        format_func=lambda r: (
            ("Hiện tại · " if r == run else "Lịch sử · ") + str(r)[:8]
        ),
    )
    st.session_state.selected_run_id = selected
    _, row, _ = dash._resolve_selected_run(runs)
    if selected != run:
        st.info("Đang xem lịch sử. Chỉ có thể duyệt và phát hành trên lượt hiện tại.")
    else:
        dash.render_stepper(
            dash._build_stepper_stages(overview, row, threshold), cols=6
        )
        dash._render_kpi_cards(overview, run, row, threshold, False, path("review"))
        if gate:
            st.caption(
                f"Gold · {gate['eligible']:,}/{gate['total']:,} hồ sơ · Ngưỡng {threshold}% · DQ Score phản ánh thời điểm kiểm định, trước xác minh."
            )
    dash._render_charts(db, overview, selected, threshold, False)
    dash._render_harmonization_card(overview, False)
    dash._render_drilldown_expander(db, selected, row)
    with st.expander("Luật kiểm tra của lượt đã chọn"):
        st.dataframe(dash.get_rule_summaries(db, selected), hide_index=True)
    with st.expander("Nhật ký lô"):
        st.dataframe(batches.checkpoints(reg, bid), hide_index=True)


def manage(reg):
    group = st.selectbox("Lọc theo bệnh viện", ["Tất cả", *batches.HOSPITALS])
    rows = batches.list_batches(reg, None if group == "Tất cả" else group)
    st.caption(f"{len(rows)} lô · Chọn lô ở thanh bên để làm việc.")
    if rows:
        st.dataframe(
            [
                {
                    "Bệnh viện": r["hospital"],
                    "Tệp": r["filename"],
                    "Dòng Bronze": r["bronze_rows"],
                    "Trạng thái": review._STATE[r["state"]],
                    "Mã lô": r["batch_id"],
                }
                for r in rows
            ],
            hide_index=True,
        )
    review.gold_list(reg, group)
    return group


def render(page):
    batch = st.session_state.get("v8_batch")
    reg = database_engine()
    st.title("Nạp và chuẩn hóa dữ liệu" if page == "ingest" else PAGES[page][0])
    if page == "registry":
        group = manage(reg)
        if batch and group in ("Tất cả", batch["hospital"]) and not status(reg, batch):
            review._bronze_preview(batch)
            target = "ingest" if batch["state"] == "mapping" else "review"
            link(target, "Mở lô · " + PAGES[target][0])
        return
    if not batch:
        if page == "ingest":
            intake(reg)
        else:
            link("ingest", "Nạp dữ liệu mới")
        return
    if status(reg, batch):
        return
    state = batch["state"]
    if page == "ingest" and state != "mapping":
        st.info("Lô đã nạp CDM. Chọn ＋ Lô mới ở thanh bên để nạp nguồn khác.")
        link("dashboard", "Mở Dashboard")
    elif state == "mapping" and page != "ingest":
        link("ingest", "Tiếp tục duyệt ánh xạ")
    elif page == "review" and state == "released":
        review.receipt_panel(reg, batch)
    else:
        with batches.batch_engine(batch["batch_id"]) as db:
            if page == "ingest":
                mapping(db, batch)
            elif page == "dashboard":
                dashboard(reg, db, batch)
            else:
                review._bronze_preview(batch)
                review._review(reg, batch, db)
