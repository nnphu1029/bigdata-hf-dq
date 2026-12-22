"""One explicit editor and one audit trail per batch."""

import csv
import streamlit as st

from agent.correction import manual
from agent.correction.executor import CorrectionError
from apps.components.ui_style import st_stretch_kwargs
from apps.views import demo_lookup
from hf_omop_demo import synthetic_reference as synth
from apps.views.stat_review import _key, _person

KINDS = {**manual.RULES, manual.IQR: "Trị số ngoại lệ có bằng chứng nhập sai"}


def notify(run, msg):
    st.session_state["review_feedback"] = {
        "run": run,
        "message": msg + " Kiểm định lại sau khi sửa xong.",
    }
    st.rerun()


def editor(registry, db, batch, reviewer):
    run = batch["run_id"]
    st.caption(
        "Chỉ sửa khi có chứng từ độc lập. Với giá trị bất thường nhưng đúng, chuyển sang Xác minh thống kê. Không nhập thông tin nhận dạng bệnh nhân."
    )
    kind = st.selectbox(
        "Nội dung cần sửa", list(KINDS), format_func=KINDS.get, key="mk" + run
    )
    person = _person("Tìm mã hồ sơ (0 là tất cả)", "mp" + run)
    if kind not in KINDS:
        st.info("Chọn nội dung cần sửa để xem đúng nhóm phép đo.")
        return
    auto = False
    if batch.get("origin") == "synthetic":
        auto = st.toggle(
            "Tự tra cứu bản gốc từ PostgreSQL",
            value=True,
            key="auto" + _key(batch["batch_id"], run),
        )
        if auto:
            st.caption(
                "Kiểm tra đề xuất và xác nhận từng phép đo. Sau khi lưu, hệ thống chọn mục đầu tiên còn lại."
            )
    key = _key(run, kind, person, auto)
    page = st.session_state.get("pg" + key, 1)
    with db.connect() as c:
        if batch.get("origin") == "synthetic":
            rows, matched, uncertain = synth.repair_page(
                registry, c, batch, kind, person, page, auto
            )
            if matched:
                st.caption(
                    f"Đã bỏ qua {matched} phép đo khớp bản gốc trong phần đã kiểm tra. Cảnh báo thống kê vẫn được giữ."
                )
            if uncertain and auto:
                st.warning(
                    f"{uncertain} mục chưa đủ căn cứ tự điền. Tắt tự tra cứu để kiểm tra bằng chứng từ riêng."
                )
        else:
            rows = manual.candidates(c, run, kind=kind, person=person, page=page)
    if page > 1 and not rows:
        st.session_state["pg" + key] = 1
        st.rerun()
    if page > 1 or len(rows) > 50:
        l, r = st.columns(2)
        if l.button("Trang trước", disabled=page == 1, key="prev" + key):
            st.session_state["pg" + key] = page - 1
            st.rerun()
        if r.button("Trang sau", disabled=len(rows) <= 50, key="next" + key):
            st.session_state["pg" + key] = page + 1
            st.rerun()
    if not rows:
        st.info(
            "Không còn phép đo phù hợp với bộ lọc này. Chọn nhóm khác hoặc kiểm định lại nếu đã sửa xong."
        )
        return
    opts = {r["issue_id"]: r for r in rows[:50]}

    def label(i):
        x = opts[i]
        return f"Hồ sơ {x['person_id']} · Phép đo {x['mid']} · {x['label']} · {x['day']} · {x['val'] or 'Thiếu'} {x['unit'] or ''}"

    custom = None
    if not auto:
        with st.expander("Đối chiếu bằng CSV riêng"):
            st.caption(
                "CSV UTF-8, tối đa 2 MB. Dùng đúng mã lô ở trên. Không nhập tên bệnh nhân. old_value là trị số hiện tại hoặc MISSING. unit là đơn vị hiện tại. Với lỗi nhãn đơn vị, new_value là nhãn mới. Các lỗi khác dùng số mới cùng đơn vị."
            )
            st.download_button(
                "Tải mẫu cột CSV",
                (",".join(demo_lookup.FIELDS) + "\n").encode("utf-8-sig"),
                file_name="reference_template.csv",
                mime="text/csv",
                on_click="ignore",
            )
            custom = st.file_uploader(
                "Chứng từ cho lô hiện tại", type=["csv"], key="evidence" + run
            )
    choice = st.selectbox(
        "Chọn phép đo cần sửa",
        list(opts),
        index=0 if auto else None,
        format_func=label,
        key="mi" + _key(key, list(opts), auto),
    )
    if not choice:
        return
    with db.connect() as c:
        item = manual.inspect_edit(c, batch, choice)
    if item["kind"] != kind:
        st.warning("Nhóm lỗi đã thay đổi. Vui lòng cập nhật lại.")
        return
    source = item["source"]
    if source:
        st.dataframe([source], hide_index=True, **st_stretch_kwargs())
    else:
        st.warning("Thiếu dữ liệu nguồn để so sánh. Không suy đoán kết quả.")
        return
    if not manual.source_available(source):
        st.warning(
            "Không tìm thấy một dòng nguồn duy nhất. Hãy kiểm tra trùng lặp và ánh xạ trước."
        )
        return
    if item["review_version"]:
        st.warning(
            "Hồ sơ đã có lịch sử xác minh. Sau khi sửa phải kiểm định lại và xác minh trên kết quả mới."
        )
    value = None
    reference = reason = ""
    if custom is not None:
        try:
            value, reference, reason = demo_lookup.lookup_upload(
                custom.getvalue(), item
            )
        except (csv.Error, ValueError, TypeError) as exc:
            st.warning(f"Chưa thể điền từ CSV. {exc} Gỡ tệp nếu cần nhập tay.")
            return
        auto = True
        st.caption(
            "Giá trị đề xuất từ CSV riêng. Kiểm tra chứng từ độc lập trước khi lưu."
        )
    elif auto:
        try:
            value, reference, reason = synth.lookup(registry, batch, item)
        except (OSError, ValueError, TypeError) as exc:
            st.warning(f"Không tự điền. {exc}")
            return
        st.caption("Nguồn đối chiếu · Bản gốc giả lập trong PostgreSQL")
    stamp = _key(item, reviewer, auto, value, reference, reason)
    if kind == manual.UNIT:
        st.warning(
            "Chỉ đổi nhãn đơn vị, không nhân hoặc chia trị số. Nếu cần quy đổi số đo, hãy kiểm tra lại ánh xạ nguồn."
        )
        new = st.selectbox(
            "Đơn vị theo chứng từ",
            item["units"],
            index=item["units"].index(value) if auto else None,
            disabled=auto,
            key="mu" + stamp,
        )
    else:
        if kind == manual.RANGE:
            st.caption(
                f"Khoảng ghi nhận từ {item['row']['range_low']} đến {item['row']['range_high']}. Không tự đưa kết quả về khoảng này."
            )
        new = st.text_input(
            f"Trị số theo chứng từ ({item['unit'] or 'thiếu đơn vị'})",
            value=value or "",
            disabled=auto,
            key="mv" + stamp,
        )
    if not new:
        return
    try:
        op = manual.plan(item, new)
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.write("Xem trước · " + label(choice))
    st.table(
        [
            {
                "Trường": "Đơn vị" if kind == manual.UNIT else "Kết quả",
                "Trước": op.old or "Trống",
                "Sau": op.new,
            }
        ]
    )
    ref = st.text_input(
        "Mã chứng từ hoặc nguồn đối chiếu (ít nhất 3 ký tự)",
        value=reference,
        disabled=auto,
        key="ref" + stamp,
    )
    why = st.text_area(
        "Lý do sửa (ít nhất 8 ký tự)", value=reason, disabled=auto, key="mr" + stamp
    )
    ready = bool(reviewer and len(ref.strip()) >= 3 and len(why.strip()) >= 8)
    sign = _key(stamp, new, ref, why)
    if auto:
        st.caption(
            "Kiểm tra dòng nguồn và bảng trước/sau. Bấm lưu để xác nhận đúng phép đo này. Tắt tra cứu hoặc gỡ CSV nếu cần nhập tay."
        )
        ok = (new, ref, why) == (value, reference, reason)
    else:
        ok = st.checkbox(
            "Tôi đã kiểm tra đúng hồ sơ, ngày đo, trị số và đơn vị",
            key="sign" + sign,
            disabled=not ready,
        )
    if st.button(
        f"Xác nhận và lưu phép đo #{item['mid']}" if auto else "Lưu một thay đổi",
        disabled=not (ok and ready),
        key="commit" + sign,
    ):
        try:
            cid = manual.save(registry, batch, item, new, reviewer, ref, why)
        except (ValueError, CorrectionError) as exc:
            st.error(str(exc))
            return
        notify(run, f"Đã lưu lần sửa #{cid} cho phép đo {op.record_id}.")


def edit_history(registry, db, batch, reviewer=None):
    key = batch["batch_id"]
    person = _person("Tra cứu theo hồ sơ (0 là tất cả)", "histpid" + key)
    page = st.number_input(
        "Trang nhật ký sửa", 1, 1000000, 1, key="hpage" + _key(key, person)
    )
    with db.connect() as c:
        data = manual.history(c, person, page)[:50]
    if not data:
        st.info("Chưa có lần sửa thủ công trên trang này.")
        return
    st.dataframe(
        [
            {
                "Mã sửa": r["correction_id"],
                "Hồ sơ": r["pid"],
                "Mã đo": r["record_id"],
                "Chỉ số": r["label"],
                "Trường": "Đơn vị"
                if r["column_name"] == "unit_source_value"
                else "Kết quả",
                "Trước": r["old_value"],
                "Sau": r["new_value"],
                "Người sửa": r["reviewer"],
                "Chứng từ": r["source_ref"],
                "Lý do": r["reason"],
                "Thời điểm": r["applied_at"],
                "Hoàn tác lúc": r["rolled_back_at"],
                "Người hoàn tác": r["rolled_back_by"],
                "Lý do hoàn tác": r["undo_reason"],
            }
            for r in data
        ],
        hide_index=True,
        **st_stretch_kwargs(),
    )
    eligible = {r["correction_id"]: r for r in data if r["can_undo"]}
    if reviewer is None or not eligible:
        return

    def label(i):
        x = eligible[i]
        return f"#{i} · Hồ sơ {x['pid']} · Phép đo {x['record_id']} · {x['new_value']} → {x['old_value'] or 'Trống'}"

    cid = st.selectbox(
        "Chọn lần sửa cần hoàn tác",
        list(eligible),
        format_func=label,
        index=None,
        key="back" + _key(key, list(eligible)),
    )
    if cid is not None:
        stamp = _key(batch["run_id"], cid, reviewer)
        reason = st.text_input("Căn cứ hoàn tác (ít nhất 8 ký tự)", key="undo" + stamp)
        if st.button(
            "Hoàn tác lần sửa đã chọn",
            disabled=not reviewer or len(reason.strip()) < 8,
            key="revert" + _key(stamp, reason),
        ):
            try:
                manual.undo(registry, batch, cid, reviewer, reason)
            except (ValueError, CorrectionError) as exc:
                st.error(str(exc))
                return
            notify(batch["run_id"], f"Đã hoàn tác lần sửa #{cid}.")
