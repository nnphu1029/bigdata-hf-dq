"""Registry review of individual and grouped statistical findings."""

import hashlib
import json

import streamlit as st

from apps.components.ui_style import st_stretch_kwargs
from hf_omop_demo.source_review import (
    ANNUAL,
    LIMIT,
    browse,
    compare,
    decide,
    evidence,
    history,
)


def _key(*items):
    return hashlib.sha256(
        json.dumps(items, default=str, sort_keys=True).encode()
    ).hexdigest()[:24]


def _fmt(x):
    return f"{x:.6g}" if isinstance(x, (float, int)) else "…"


def describe(row):
    ev = evidence(row)
    if row["rule_id"] == ANNUAL:
        return (
            f"Năm {ev.get('measurement_year', '…')} có tổ hợp nhiều chỉ số khác thường. "
            f"Điểm mô hình {_fmt(ev.get('anomaly_score'))}. Xem riêng các phép đo trong năm."
        )
    x, lo, hi = [
        ev.get(k) for k in ("canonical_value", "iqr_lower_bound", "iqr_upper_bound")
    ]
    if not all(isinstance(n, (float, int)) for n in (x, lo, hi)):
        return "Thiếu thông tin khoảng tham chiếu."
    side = (
        "thấp hơn cận dưới"
        if x < lo
        else ("cao hơn cận trên" if x > hi else "trong khoảng")
    )
    return f"{_fmt(x)} {ev.get('canonical_unit', '')} {side} · khoảng thống kê [{_fmt(lo)}, {_fmt(hi)}] · {ev.get('reference_n', '…')} quan sát"


def _person(label, key):
    return (
        st.number_input(
            label, min_value=0, max_value=2147483647, value=0, step=1, key=key
        )
        or None
    )


def show_history(engine, batch):
    key = batch["batch_id"]
    with st.container():
        name = st.text_input("Tìm theo người duyệt", key="hn" + key)
        person = _person("Lọc mã hồ sơ (0 là tất cả)", "hp" + key)
        current = st.checkbox("Chỉ lần kiểm định hiện tại", value=True, key="hc" + key)
        page = st.number_input(
            "Trang lịch sử", 1, 1000000, 1, key="hl" + _key(key, name, person, current)
        )
        with engine.connect() as c:
            log = history(c, person, name, page, batch["run_id"] if current else None)
        if log:
            st.dataframe(log, hide_index=True, **st_stretch_kwargs())
            st.caption(
                "Mỗi dòng là một quyết định. Các dòng cùng mã thao tác được ghi trong một lần duyệt."
            )
        else:
            st.info("Không có quyết định phù hợp ở trang này.")


def verify_panel(engine, batch, name, registry=None):
    run = batch["run_id"]
    with st.container():
        st.caption(
            "Xác minh khi phép đo hợp lệ. Nếu phát hiện nhập sai, dùng Sửa thủ công. Mỗi quyết định chỉ có hiệu lực trong lượt kiểm định này."
        )
        with engine.connect() as c:
            stats = browse(c, run)
        total = sum(x[1] for x in stats)
        done = sum(x[2] for x in stats)
        if not total:
            st.info("Không có cảnh báo thống kê cần xác minh.")
            return
        st.progress(
            done / total,
            text=f"Đã xác minh {done}/{total} cảnh báo ({done / total:.1%}) · còn {total - done}",
        )
        mode = st.radio(
            "Danh sách",
            ["Chưa xác minh", "Đã xác minh"],
            horizontal=True,
            key="mode" + run,
        )
        undo = mode == "Đã xác minh"
        counts = {
            r: (y if undo else n - y)
            for r, n, y in sorted(stats, key=lambda x: (x[0] == ANNUAL, x[0]))
            if (y if undo else n - y)
        }
        if not counts:
            st.info("Danh sách này đang trống.")
            return
        rule = st.selectbox(
            "Chọn quy tắc",
            list(counts),
            format_func=lambda x: f"{x} · {counts[x]}",
            key="rule" + run + mode,
        )
        person = _person("Mã hồ sơ (0 là tất cả)", "pers" + run + mode + rule)
        page = st.number_input(
            "Trang cảnh báo", 1, 1000000, 1, key="page" + _key(run, mode, rule, person)
        )
        with engine.connect() as c:
            rows = browse(c, run, rule=rule, person=person, verified=undo, page=page)
        if not rows:
            st.info("Không có kết quả. Kiểm tra mã hồ sơ hoặc quay về trang 1.")
            return
        annual = rule == ANNUAL
        if not annual and any(r["event_timestamp"] is None for r in rows):
            st.warning(
                "Có cảnh báo thiếu ngày đo. Với kết quả từ bản cũ, hãy kiểm định lại lô. "
                "Lần kiểm định mới sẽ yêu cầu xác minh lại. Nếu vẫn thiếu, kiểm tra dữ liệu nguồn."
            )
        st.caption(
            f"Mỗi trang tối đa {LIMIT} cảnh báo. Giá trị khác thường không đủ để kết luận dữ liệu sai."
        )
        table = [
            {
                "Hồ sơ": r["person_id"],
                "Mã đo": r["record_id"] or "Theo năm",
                "Thời điểm": str(r["event_timestamp"] or "Thiếu ngày")[:10],
                "Diễn giải": describe(r),
                "Cảnh báo": r["issue_id"],
            }
            for r in rows
        ]
        st.dataframe(table, hide_index=True, **st_stretch_kwargs())
        opts = {r["issue_id"]: r for r in rows}

        def label(i):
            r = opts[i]
            return f"Hồ sơ {r['person_id']} · {str(r['event_timestamp'] or 'Thiếu ngày')[:10]} · {r['record_id'] or 'Theo năm'} · {i[:8]}"

        key = "select" + _key(rows, mode)
        if annual:
            choice = st.selectbox(
                "Chọn một hồ sơ theo năm",
                list(opts),
                format_func=label,
                index=None,
                key=key,
            )
            ids = [choice] if choice else []
        else:
            whole = st.checkbox("Chọn cả trang để xem trước", key="whole" + key)
            ids = st.multiselect(
                "Chọn một hoặc nhiều cảnh báo có cùng căn cứ",
                list(opts),
                format_func=label,
                default=list(opts) if whole else [],
                key=key + str(whole),
                max_selections=LIMIT,
            )
        if not ids:
            return
        picked = [opts[i] for i in ids]
        with engine.connect() as c:
            checked = compare(c, picked, batch["mapping_json"])
        st.subheader("Xem trước quyết định")
        st.write(
            f"{len(ids)} cảnh báo · {len({r['person_id'] for r in picked})} hồ sơ · {rule}"
        )
        st.caption(
            "Bronze là dữ liệu đầu vào của lô. OMOP là dữ liệu đã chuẩn hóa. Đơn vị có thể đến từ ánh xạ hoặc mặc định. Khớp chỉ xác nhận sự nhất quán khi chuyển đổi, chưa chứng minh dữ liệu gốc đúng."
        )
        if annual:
            st.write(describe(picked[0]))
            st.write("Các đặc trưng mô hình", evidence(picked[0]).get("features", []))
            st.caption(
                "Các phép đo có dữ liệu trong năm là thông tin đối chiếu, không phải nguyên nhân đã xác định của cảnh báo."
            )
        lines = [
            {"Hồ sơ": r["person_id"], "Cảnh báo": r["issue_id"][:8], **line}
            for r in picked
            for line in checked[r["issue_id"]]["lines"]
        ]
        if lines:
            concise = [
                {
                    "Hồ sơ": x["Hồ sơ"],
                    "Ngày": x["Ngày"],
                    "Chỉ số": x["Chỉ số"],
                    "Nguồn": x["Giá trị gốc"] + " " + x["Đơn vị"],
                    "OMOP": x["Giá trị OMOP"] + " " + str(x["Đơn vị OMOP"] or ""),
                    "Chuẩn": x["Sau quy đổi"] + " " + str(x["Đơn vị chuẩn"] or ""),
                    "Đối chiếu": x["Đối chiếu"],
                    "Chứng từ sửa": x.get("Chứng từ", ""),
                    "Mã dòng nguồn": x["Mã dòng nguồn"],
                    "Cột gốc": x["Cột gốc"],
                    "Mã đo": x["Mã đo"],
                    "Căn cứ đơn vị": x["Căn cứ đơn vị"],
                    "Cảnh báo": x["Cảnh báo"],
                }
                for x in lines
            ]
            if registry is not None and batch.get("origin") == "synthetic":
                from hf_omop_demo import synthetic_reference as synth
                from agent.correction.manual import source_available

                data = synth.originals(
                    registry, batch, {x["Mã dòng nguồn"] for x in lines}
                )
                uncertain = set()
                for line, display in zip(lines, concise, strict=True):
                    try:
                        if not source_available(line):
                            raise ValueError("Nguồn chưa rõ")
                        v, u, _, _ = synth.compare(
                            line, data.get(line["Mã dòng nguồn"])
                        )
                        display["Trước tiêm lỗi"] = f"{v} {u}"
                        matches = u == line["Đơn vị OMOP"] and v == float(
                            line["Giá trị OMOP"]
                        )
                        display["So với bản gốc"] = "Khớp" if matches else "Khác"
                    except (ValueError, TypeError, KeyError):
                        matches = False
                        display["So với bản gốc"] = "Chưa đối chiếu được"
                    if not matches:
                        uncertain.add(line["Mã đo"])
                if uncertain:
                    st.warning(
                        f"{len(uncertain)} phép đo khác bản gốc hoặc chưa đối chiếu được. Kiểm tra trước khi quyết định, bỏ chọn cảnh báo chưa đủ căn cứ. Có thể sửa trị số sai ở mục Sửa thủ công."
                    )
            st.dataframe(concise, hide_index=True, **st_stretch_kwargs())
        if not undo and any("Chứng từ" in x for x in lines):
            st.warning(
                "Có phép đo đã sửa khác dữ liệu nguồn. Đối chiếu lại chứng từ được ghi trong bảng trước khi xác minh."
            )
        problems = [
            label(i) + " · " + checked[i]["note"] for i in ids if not checked[i]["ok"]
        ]
        if problems and not undo:
            st.error("Chưa thể xác minh. Bỏ chọn các mục sau hoặc kiểm tra nguồn.")
            st.text("\n".join(problems))
            return
        if undo:
            st.dataframe(
                [
                    {
                        "Hồ sơ": r["person_id"],
                        "Người xác minh": r["reviewer"],
                        "Căn cứ": r["reason"],
                    }
                    for r in picked
                ],
                hide_index=True,
            )
        stamp = _key(picked, checked, undo, name)
        reason = st.text_area(
            "Lý do thu hồi"
            if undo
            else "Nguồn đã đối chiếu và căn cứ chung (ít nhất 8 ký tự)",
            key="why" + stamp,
        )
        st.caption(
            "Không nhập thông tin định danh bệnh nhân. Không xác nhận chỉ để đạt ngưỡng Gold."
        )
        ok = st.checkbox(
            "Tôi xác nhận thu hồi toàn bộ mục đã chọn"
            if undo
            else "Tôi đã đối chiếu từng mục với nguồn và có đủ căn cứ xác nhận tất cả đều hợp lệ",
            key="ok" + stamp,
        )
        action = "Thu hồi" if undo else "Xác minh"
        if st.button(
            f"{action} {len(ids)} cảnh báo",
            key="save" + stamp,
            disabled=not (ok and name.strip() and len(reason.strip()) >= 8),
        ):
            token = decide(
                engine,
                picked,
                checked,
                batch["mapping_json"],
                name,
                reason,
                revoke=undo,
            )
            st.session_state["review_feedback"] = {
                "run": run,
                "message": f"{action} thành công {len(ids)} cảnh báo · mã {token[:8]}. Hồ sơ còn lỗi khác vẫn bị chặn.",
            }
            st.rerun()
