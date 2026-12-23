"""Batch navigation, live Gold assessment and release receipt."""

import json
import streamlit as st
from apps.components.ui_style import format_ts_vn
from apps.views.stat_review import _key
from hf_omop_demo import registry_batches as b
from hf_omop_demo.gold import blockers
from hf_omop_demo.source_review import other_blockers


def theme():
    st.html("""<style>
    [data-testid="stMainBlockContainer"]{max-width:1220px;padding:3rem 1.6rem 5rem}
    .mhbrand{font-size:.82rem;letter-spacing:.12em;font-weight:700;display:flex;align-items:center;gap:.75rem}
    .mhbrand svg{background:#08796e;border-radius:10px;padding:5px}
    .mhbrand span{font-weight:450;opacity:.78;letter-spacing:0;border-left:1px solid #82969575;padding-left:12px}
    .mhflow{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin:4px 0 10px}
    .mhflow div{border-top:4px solid #93a4ae50;padding:9px 3px;font-size:.9rem;opacity:.67}
    .mhflow .done{border-color:#18a595;opacity:1}
    .mhflow .active{border-color:#e3a238;font-weight:700;opacity:1}
    [data-testid="stMetric"]{padding:12px 16px;border-radius:12px;border:1px solid #8dabb344;background:#86bcb20a}
    [data-testid="stMetricValue"]{font-size:1.65rem;font-weight:650}
    [data-testid="stRadio"] [role="radiogroup"]{gap:10px}
    [data-testid="stRadio"] [role="radiogroup"] label{border:1px solid #8dabb355;border-radius:9px;padding:6px 10px;margin:0}
    [data-testid="stRadio"] label:has(input:checked){background:#0caa9218;border-color:#0caa92}
    @media(max-width:700px){.mhflow{grid-template-columns:repeat(2,1fr)}.mhbrand span{display:none}}
    </style><div class="mhbrand"><svg height="32" width="32" viewBox="0 0 32 32"><path d="M1 17H9L13 6L19 26L23 17H31" stroke="white" stroke-width="3" fill="none"/></svg>MEDHARMONIQ <span>Sổ bộ suy tim Việt Nam · Quản lý dữ liệu</span></div>""")


def flow(step):
    labels = ["Tiếp nhận", "Ánh xạ OMOP", "Kiểm định", "Duyệt và sửa", "Gold"]
    stages = []
    for i, label in enumerate(labels, 1):
        state = "done" if i < step else "active" if i == step else ""
        stages.append(
            f'<div class="{state}">{"✓" if i < step else f"0{i}"} &nbsp; {label}</div>'
        )
    st.html('<div class="mhflow">' + "".join(stages) + "</div>")


@st.fragment(run_every=4)
def watch(bid, state):
    if any(
        x["batch_id"] == bid and x["state"] != state for x in b.list_batches(_engine())
    ):
        st.rerun()
    st.info("Đang chờ worker xử lý. Trạng thái tự cập nhật mỗi 4 giây.")


def _engine():
    from apps.components.db import database_engine

    return database_engine()


def action(rule):
    if rule.startswith("IQR_") or rule == "IF_PATIENT_YEAR_FEATURES":
        return "Xác minh thống kê"
    if rule in (
        "MEASUREMENT_RESULT_MISSING",
        "MEASUREMENT_UNIT_UNMAPPED",
        "MEASUREMENT_OUTSIDE_RECORDED_RANGE",
    ):
        return "Sửa thủ công"
    return "Xem đề xuất hoặc kiểm tra nguồn"


def summary(engine, batch, current, details, release=None):
    total = current["total"]
    count = current["eligible"]
    threshold = release["threshold"] if release else batch["gold_threshold"]
    need = (total * threshold + 99) // 100
    a, b1, c, d = st.columns(4)
    a.metric("Tổng hồ sơ", f"{total:,}")
    b1.metric("Đã phát hành" if release else "Đủ điều kiện", f"{count:,}")
    c.metric("Giữ lại", f"{total - count:,}")
    d.metric("Tỷ lệ đạt", f"{current['percent']:.2f}%")
    if not release:
        st.progress(
            min(count / max(need, 1), 1.0),
            text=f"Gold · Ngưỡng {threshold}%　|　{count:,} / {need:,} hồ sơ cần đạt",
        )
    history = b.checkpoints(engine, batch["batch_id"])
    with st.expander("Chi tiết hồ sơ bị giữ lại và các lần kiểm định"):
        if details:
            st.dataframe(
                [
                    {
                        "Quy tắc": r["rule_id"],
                        "Hồ sơ": r["people"],
                        "Chỉ còn 1 cảnh báo": r["single_issue"],
                        "Phát hiện": r["issues"],
                        "Cách xử lý": action(r["rule_id"]),
                    }
                    for r in details
                ],
                hide_index=True,
            )
            st.caption(
                "Một hồ sơ có thể nằm trong nhiều nhóm. Cột thứ ba đếm hồ sơ chỉ còn một phát hiện chặn Gold."
            )
        else:
            st.caption("Không có cảnh báo chặn theo hồ sơ.")
        if history:
            st.dataframe(
                [
                    {
                        "Kiểm định": i,
                        "Giờ Việt Nam": format_ts_vn(
                            r["checked_at"], "%d/%m/%Y %H:%M:%S"
                        ),
                        "Đạt ngay sau DQ": r["eligible"],
                        "Tổng": r["total"],
                        "Mã lượt": r["run_id"],
                    }
                    for i, r in enumerate(history, 1)
                ],
                hide_index=True,
            )
            st.caption(
                "Số đếm tại thời điểm kiểm định, trước xác minh. Chỉ lưu các mốc kể từ V5."
            )
    report = {
        "batch_id": batch["batch_id"],
        "hospital": batch["hospital"],
        "run_id": batch["run_id"],
        "bronze_rows": batch["bronze_rows"],
        "status": batch["state"],
        "threshold": threshold,
        "assessment": current,
        "remaining": details,
        "checkpoints": history,
        "release": release,
    }
    st.download_button(
        "Tải báo cáo lô · JSON",
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        file_name=f"Gold_{batch['batch_id'][:8]}.json",
        mime="application/json",
        on_click="ignore",
    )


def overview(engine, db, batch, current, pending):
    with db.connect() as c:
        details = blockers(c, batch["run_id"])
        other = other_blockers(c, batch["run_id"])
    summary(engine, batch, current, details)
    need = (batch["gold_threshold"] * current["total"] + 99) // 100
    if pending:
        st.info(
            f"Tiếp theo · Duyệt hoặc từ chối {pending} phương án của Agent. Xác minh và phát hành đang khóa."
        )
    elif current["passed"]:
        st.success(
            "Đạt ngưỡng. Xem lại hồ sơ bị giữ và xác nhận phát hành ở cuối trang."
        )
    elif current["total"] - other < need:
        st.warning(
            f"Còn thiếu {need - current['eligible']} hồ sơ. Chỉ xác minh thống kê thì tối đa đạt {current['total'] - other}. Cần xử lý thêm ít nhất {need - current['total'] + other} hồ sơ có lỗi khác."
        )
    else:
        st.info(
            f"Còn thiếu {need - current['eligible']} hồ sơ. Nếu đã sửa xong, chọn Xác minh thống kê."
        )


def publish(engine, batch, gate, pending, name):
    bid, run = batch["batch_id"], batch["run_id"]
    ready = bool(gate and gate["passed"] and not pending)
    if not ready:
        if not gate and not pending:
            st.warning(
                "Kết quả cũ không dùng được để phát hành. Hoàn tất sửa và kiểm định lại. Nếu có lỗi toàn lô, hãy kiểm tra nguồn."
            )
        if not pending:
            consent = True
            if gate and gate["review_revision"]:
                consent = st.checkbox(
                    "Tôi hiểu lượt mới không kế thừa xác minh hiện tại",
                    key="fresh" + _key(bid, run, gate),
                )
            if st.button(
                "Đưa lô vào hàng đợi kiểm tra lại",
                disabled=not consent,
                key="rq" + run,
                type="primary" if not gate else "secondary",
            ):
                b.requeue(engine, bid, expected_run=run)
                st.rerun()
        st.button("Phát hành vào Gold chung", disabled=True, key="locked" + run)
        return
    stamp = _key(bid, gate, name, batch["gold_threshold"], batch["threshold_seq"])
    with st.container(border=True):
        st.subheader("Xác nhận phát hành Gold")
        st.write(
            f"Bệnh viện {batch['hospital']} · {gate['eligible']} hồ sơ được phát hành · {gate['total'] - gate['eligible']} hồ sơ giữ lại · Ngưỡng {batch['gold_threshold']}%"
        )
        st.caption(f"Mã lô {bid} · Lượt DQ {run}")
        st.text("Người phát hành · " + (name or "Nhập tên ở ô Người duyệt"))
        agree = st.checkbox(
            "Tôi xác nhận kết quả xét duyệt và đồng ý khóa chỉnh sửa lô này",
            key="okpub" + stamp,
            disabled=not name,
        )
        if st.button(
            "Phát hành vào Gold chung",
            key="pub" + stamp,
            type="primary",
            disabled=not (name and agree),
        ):
            b.release(
                engine,
                bid,
                batch["gold_threshold"],
                reviewer=name,
                confirmed=agree,
                expected_count=gate["eligible"],
                expected_run=run,
                expected_revision=gate["review_revision"],
            )
            st.rerun()
