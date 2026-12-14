"""'Duyệt Data Quality' tab: agent explanation, error vs corrected preview, approve-and-apply, rollback."""
from __future__ import annotations

import html
import json
import os
from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy.engine import Engine

from agent.cdm_stub import review_proposal
from agent.correction import apply_proposal, rollback_proposal
from agent.correction.models import FixOp
from agent.correction.preview import before_after_frame
from apps.components.db import safe_query
from apps.components.ui_style import st_stretch_kwargs
from apps.components.workflow import next_step, start_check
from hf_omop_demo.ui_backend import log_event

_SEV_BADGE = {"ERROR": "dq-badge-error", "WARNING": "dq-badge-warn", "REVIEW": "dq-badge-review", "INFO": "dq-badge-info"}
_RISK_BADGE = {"low": "dq-badge-ok", "medium": "dq-badge-warn", "high": "dq-badge-error"}
_RISK_VI = {"low": "rủi ro thấp", "medium": "rủi ro vừa", "high": "rủi ro cao"}
_STATUS_VI = {"pending": "Chờ duyệt", "approved": "Đã duyệt & thực thi",
              "rejected": "Từ chối", "accepted_risk": "Chấp nhận rủi ro (KHÔNG sửa)"}

# to_jsonb(p) keeps the query valid on databases created before the correction columns existed
_PROPOSAL_SQL = """
SELECT p.run_id, p.group_id, g.rule_id, g.severity, g.table_name, g.issue_count,
       p.recommendation, p.status, p.reviewer, p.reviewed_at,
       to_jsonb(p) ->> 'sql_preview' AS sql_preview,
       to_jsonb(p) ->> 'explanation' AS explanation,
       to_jsonb(p) ->> 'fix_type' AS fix_type,
       (to_jsonb(p) ->> 'confidence')::float AS confidence,
       to_jsonb(p) ->> 'risk' AS risk,
       to_jsonb(p) ->> 'source' AS source,
       to_jsonb(p) ->> 'ops_json' AS ops_json,
       COALESCE((to_jsonb(p) ->> 'affected_rows')::int, 0) AS affected_rows,
       COALESCE(to_jsonb(p) ->> 'applied_status', 'not_applied') AS applied_status,
       to_jsonb(p) ->> 'apply_error' AS apply_error
FROM analytics.cdm_proposal p JOIN analytics.issue_group g USING (run_id, group_id)
WHERE p.run_id = :run_id
ORDER BY (p.status = 'pending') DESC, (to_jsonb(p) ->> 'ops_json' IS NOT NULL) DESC, g.issue_count DESC, g.rule_id, p.group_id
"""


def _badge(cls: str, label: str) -> str:
    return f'<span class="dq-badge {cls}">{html.escape(label)}</span>'


def _ops(raw: Any) -> list[FixOp]:
    if raw is None or (isinstance(raw, float) and pd.isna(raw)) or not str(raw).strip():
        return []
    try:
        return [FixOp.from_dict(o) for o in json.loads(str(raw))]
    except (ValueError, KeyError, TypeError):
        return []


def _clinical_values(row: dict[str, Any]) -> str:
    fields = {
        "person_id": "BN", "condition_source_value": "Chẩn đoán", "condition_start_date": "Từ",
        "condition_end_date": "Đến", "drug_source_value": "Thuốc", "drug_exposure_start_date": "Từ",
        "drug_exposure_end_date": "Đến", "quantity": "Số lượng", "measurement_source_value": "Chỉ số",
        "measurement_date": "Ngày", "value_as_number": "Giá trị", "unit_source_value": "Đơn vị",
        "range_low": "Min", "range_high": "Max",
    }
    return " · ".join(f'<span class="dq-clinical">{label} {html.escape(str(row[k]))}</span>' for k, label in fields.items() if row.get(k) is not None)


def _render_preview(prop: pd.Series, ops: list[FixOp]) -> None:
    df = before_after_frame(ops, limit=100)
    n_rows = int(prop["affected_rows"] or 0)
    total = int(prop["issue_count"] or 0)
    partial = " · Chỉ sửa một phần, cần kiểm tra lại" if n_rows < total and ops[0].kind != "delete" else ""
    st.caption(f"{n_rows:,} bản ghi thay đổi · {total:,} phát hiện{partial}" +
               (" · Hiển thị 100 thay đổi đầu tiên" if len(ops) > 100 else ""))
    rows = []
    for op, (table, record_id, column, old, new) in zip(ops, df.itertuples(index=False, name=None)):
        if op.kind == "delete":
            rows.append(
                f"<tr><td>Trùng hoàn toàn<small>Chỉ khác ID</small></td>"
                f"<td><b>Xóa #{op.record_id}</b><br>{_clinical_values(op.expected_row)}</td>"
                f"<td><b>Giữ #{int(op.new)}</b><br>{_clinical_values(op.keeper_row)}</td></tr>"
            )
            continue
        rows.append(
            f"<tr><td>#{html.escape(str(record_id))}"
            f"<small>{html.escape(str(table))}.<wbr>{html.escape(str(column))}</small></td>"
            f"<td>{html.escape(str(old))}</td><td>{html.escape(str(new))}</td></tr>"
        )
    st.html(
        '<div class="dq-preview" tabindex="0"><table aria-label="Xem trước thay đổi">'
        '<thead><tr><th>Bản ghi</th><th>Trước (lỗi)</th><th>Sau (đề xuất)</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def _bulk_low_risk(engine: Engine, run_id: str, props: pd.DataFrame, reviewer: str) -> None:
    pend = props[(props["status"] == "pending") & (props["risk"] == "low") & props["ops_json"].notna()]
    done = fail = 0
    errors: list[str] = []
    for gid, rule in zip(pend["group_id"], pend["rule_id"]):
        res = apply_proposal(engine, run_id, str(gid), reviewer, "Duyệt hàng loạt: đề xuất rủi ro thấp")
        if res.ok:
            done += 1
            log_event(engine, f"'{reviewer}' duyệt và áp dụng {rule}: {res.message}", source="review", run_id=run_id)
        else:
            fail += 1
            errors.append(f"{rule}: {res.message}")
    st.session_state["_dq_bulk_msg"] = (done, fail, errors)


def _decide(engine: Engine, prop: pd.Series, reviewer: str, action: str, reason: str = "") -> None:
    rid, gid, rule = str(prop["run_id"]), str(prop["group_id"]), str(prop["rule_id"])
    try:
        if action in ("apply", "undo"):
            res = (apply_proposal(engine, rid, gid, reviewer, "Duyệt trên giao diện")
                   if action == "apply" else rollback_proposal(engine, rid, gid, reviewer))
            if not res.ok:
                raise ValueError(res.message)
            message = res.message
        else:
            if not review_proposal(engine, rid, gid, reviewer, action, reason=reason):
                raise ValueError("Đề xuất đã được xử lý hoặc không còn hợp lệ.")
            message = "Đã chấp nhận giữ nguyên dữ liệu." if action == "accepted_risk" else "Đã từ chối đề xuất."
    except Exception as exc:
        st.session_state["review_feedback"] = {"run": rid, "error": str(exc)}
    else:
        log_event(engine, f"{reviewer} · {rule} ({prop['table_name']}) · {message}",
                  level="WARN" if action == "undo" else "INFO", source="review", run_id=rid)
        st.session_state["review_feedback"] = {
            "run": rid, "group": gid, "action": action, "message": f"{rule} · {message}",
        }
    st.rerun()


def _review_banner(engine: Engine, run_id: str, props: pd.DataFrame, overview: dict[str, Any]) -> None:
    feedback = st.session_state.get("review_feedback") or {}
    action, message, label = next_step(overview)
    if feedback.get("run") == run_id:
        if feedback.get("error"):
            st.error(feedback["error"])
        else:
            hint = "Chạy lại DQ để cập nhật Gold." if overview.get("has_post_dq_changes") else "Đối chiếu các nhóm còn lại." if (props["status"] == "pending").any() else "Kiểm tra Cổng Gold."
            st.success(f"{feedback['message']} **Bước tiếp theo** · {hint}", icon="✅")
            undo, advance, check = st.columns([1, 1.3, 1.5])
            prev = props.loc[props["group_id"] == feedback["group"]]
            reviewer = st.session_state.get("drawer_reviewer", st.session_state.get("reviewer_name", "")).strip()
            if feedback["action"] == "apply" and not prev.empty and prev.iloc[0]["applied_status"] in ("applied", "applied_partial"):
                if undo.button("↩ Hoàn tác", disabled=not reviewer, **st_stretch_kwargs()):
                    _decide(engine, prev.iloc[0], reviewer, "undo")
            pending = props.loc[props["status"] == "pending", "group_id"].tolist()
            if advance.button("Đề xuất tiếp theo →", disabled=not pending, **st_stretch_kwargs()):
                st.session_state.update(review_status="Chờ xử lý", review_kind="Tất cả", review_open_gold=False,
                                        review_choice=next((g for g in pending if g != feedback["group"]), pending[0]))
                st.session_state.pop("review_feedback", None)
                st.rerun()
            if check.button("▶ Chạy lại kiểm tra DQ", type="primary", **st_stretch_kwargs()):
                start_check(engine, "after_correction")
                st.rerun()
            return
    with st.container(border=True, key="dq_review_next"):
        desc, cta = st.columns([3.5, 1], vertical_alignment="center")
        desc.markdown(f"**Bước tiếp theo** · {message}")
        if action == "run" and cta.button(label, type="primary", key="review_rerun", **st_stretch_kwargs()):
            start_check(engine, "after_correction")
            st.rerun()
        elif action == "gold" and cta.button("Xem Cổng Gold", key="review_gold", **st_stretch_kwargs()):
            st.session_state["review_open_gold"] = True
            st.rerun()


def load_review_proposals(engine: Engine, run_id: str) -> pd.DataFrame | None:
    return safe_query(_PROPOSAL_SQL, {"run_id": run_id}, engine=engine)


def render_review_summary(engine: Engine, run_id: str, overview: dict[str, Any], *, compact: bool) -> pd.DataFrame | None:
    props = load_review_proposals(engine, run_id)
    if props is None:
        st.error("Không thể đọc đề xuất của lần kiểm tra này.")
        return None
    cnt = props["status"].value_counts()
    pending = int(cnt.get("pending", 0))
    done = len(props) - pending
    st.progress(done / len(props) if len(props) else 1.0, text=f"Đã xử lý {done}/{len(props)} nhóm")
    summary = [
        ("Chờ xử lý", pending),
        ("Có bản sửa tự động", (props["ops_json"].notna() & (props["status"] == "pending")).sum()),
        ("Đã áp dụng", cnt.get("approved", 0)),
        ("Giữ nguyên", cnt.get("accepted_risk", 0)),
        ("Từ chối", cnt.get("rejected", 0)),
    ]
    chips = "".join(f"<span><b>{int(value):,}</b>{label}</span>" for label, value in summary)
    st.html(f'<div class="dq-chip-bar">{chips}</div>')
    if not compact or st.session_state.get("review_feedback"):
        _review_banner(engine, run_id, props, overview)
    return props


def _queue(engine: Engine, run_id: str, props: pd.DataFrame) -> tuple[str, pd.Series | None]:
    st.session_state.setdefault("drawer_reviewer", st.session_state.get("reviewer_name", "bacsi01"))
    reviewer = st.text_input("Người duyệt", key="drawer_reviewer").strip()
    st.session_state["reviewer_name"] = reviewer
    if msg := st.session_state.pop("_dq_bulk_msg", None):
        done, fail, errors = msg
        (st.success if not fail else st.warning)(f"Đã áp dụng {done} đề xuất" + (f", {fail} bị chặn: " + "; ".join(errors[:3]) if fail else "."))
    pending = props["status"] == "pending"
    auto = props["ops_json"].notna()
    low = props[pending & (props["risk"] == "low") & auto]
    if os.getenv("CORRECTION_ALLOW_BULK", "0") == "1" and len(low) and st.button(
        f"Duyệt & áp dụng {len(low)} đề xuất rủi ro thấp", key="drawer_dq_bulk", disabled=not reviewer,
        **st_stretch_kwargs(),
    ):
        _bulk_low_risk(engine, run_id, props, reviewer)
        st.rerun()
    left, right = st.columns(2)
    status = left.selectbox("Trạng thái", ["Chờ xử lý", "Đã xử lý", "Tất cả"], key="review_status")
    kind = right.selectbox("Loại đề xuất", ["Tất cả", "Có bản sửa tự động", "Thủ công"], key="review_kind")
    visible = props.loc[((status == "Tất cả") | (pending == (status == "Chờ xử lý"))) &
                        ((kind == "Tất cả") | (auto == (kind == "Có bản sửa tự động")))]
    if visible.empty:
        st.info("Không có đề xuất khớp bộ lọc.")
        return reviewer, None
    idx = visible.set_index("group_id", drop=False)
    shared_rules = set(idx.loc[idx["rule_id"].duplicated(keep=False), "rule_id"])

    def _label(gid: str) -> str:
        row = idx.loc[gid]
        tag = ":green-badge[Tự sửa]" if pd.notna(row["ops_json"]) else ":orange-badge[Thủ công]"
        risk = _RISK_VI.get(str(row["risk"]), "cần đánh giá")
        state = "" if row["status"] == "pending" else f" · {_STATUS_VI.get(row['status'], row['status'])}"
        table = f" · {row['table_name']}" if row["rule_id"] in shared_rules else ""
        return f"**{row['rule_id']}**{table}  \n{tag} {int(row['issue_count']):,} phát hiện · {risk}{state}"

    if st.session_state.get("review_choice") not in idx.index:
        st.session_state["review_choice"] = idx.index[0]
    with st.container(height=395, border=False, key="dq_queue"):
        selected = st.radio(f"Hàng đợi · {len(idx)} nhóm", idx.index.tolist(), format_func=_label, key="review_choice")
    return reviewer, idx.loc[selected]


def render_dq_review_tab(engine: Engine, run_id: str, props: pd.DataFrame | None, *, compact: bool = False) -> None:
    if props is None or props.empty:
        st.info("Lần kiểm tra này chưa có đề xuất nào.")
        return
    left, right = (st.container(), st.container()) if compact else st.columns([1.15, 2.25], gap="medium")
    with left.container(border=True, key="dq_master"):
        reviewer, prop = _queue(engine, run_id, props)
    with right.container(border=True, key="dq_detail"):
        if prop is None:
            st.info("Chọn bộ lọc khác để xem chi tiết hoặc chuyển sang Cổng Gold để kiểm tra điều kiện phát hành.")
        else:
            _detail(engine, prop, reviewer)


def _detail(engine: Engine, prop: pd.Series, reviewer: str) -> None:
    ops = _ops(prop["ops_json"])
    sev = str(prop["severity"]).upper()
    chips = _badge(_SEV_BADGE.get(sev, "dq-badge-info"), sev)
    risk = str(prop["risk"] or "high")
    chips += _badge(_RISK_BADGE.get(risk, "dq-badge-warn"), _RISK_VI.get(risk, risk))
    if ops:
        chips += _badge("dq-badge-info", f"tin cậy {float(prop['confidence'] or 0):.0%}")
        if str(prop["source"]) == "llm":
            chips += _badge("dq-badge-review", "LLM đề xuất")
    else:
        chips += _badge("dq-badge-warn", "Thủ công")
    chips += _badge("dq-badge-info", str(prop["table_name"]))
    st.html(f'<div class="dq-rule-meta"><strong>{html.escape(str(prop["rule_id"]))}</strong>{chips}</div>')
    st.markdown(f"**{prop['recommendation']}**")
    if pd.notna(prop["explanation"]) and str(prop["explanation"]).strip():
        st.write(str(prop["explanation"]))
    if not ops and pd.notna(prop["ops_json"]):
        st.error("Đề xuất thiếu dữ liệu hợp lệ. Hãy chạy lại DQ để tạo đề xuất mới.")
    if ops:
        _render_preview(prop, ops)
        if pd.notna(prop["sql_preview"]) and str(prop["sql_preview"]).strip():
            with st.expander("Xem trước SQL"):
                st.code(str(prop["sql_preview"]), language="sql")
                st.caption("Chỉ để tham khảo. Agent kiểm tra giá trị cũ và lưu sổ cái trước khi sửa.")
    status, applied = str(prop["status"]), str(prop["applied_status"])
    key = f"{prop['run_id']}_{prop['group_id']}"
    stretch = st_stretch_kwargs()
    if status == "pending":
        if applied == "failed":
            st.warning(f"Lần áp dụng trước bị chặn: {prop['apply_error']}")
        reason = "" if ops else st.text_input("Lý do giữ nguyên (ít nhất 8 ký tự) hoặc từ chối", key=f"reason_{key}").strip()
        approve, reject = st.columns([2, 1])
        label = f"Duyệt & áp dụng {len(ops)} thay đổi" if ops else "Chấp nhận giữ nguyên"
        blocked = not reviewer or (not ops and (len(reason) < 8 or pd.notna(prop["ops_json"])))
        if approve.button(label, key=f"drawer_approve_{key}", type="primary", disabled=blocked, **stretch):
            _decide(engine, prop, reviewer, "apply" if ops else "accepted_risk", reason)
        if reject.button("Từ chối", key=f"drawer_reject_{key}", disabled=not reviewer, **stretch):
            _decide(engine, prop, reviewer, "rejected", reason)
    else:
        st.caption(f"Trạng thái: **{_STATUS_VI.get(status, status)}** · Người duyệt: {prop['reviewer']}")
        if applied == "applied_partial":
            st.warning("Chỉ một phần thao tác đã được áp dụng. Hãy chạy lại DQ để xác nhận.")
        if applied in {"applied", "applied_partial"} and st.button("↩ Hoàn tác thay đổi", key=f"drawer_rollback_{key}", disabled=not reviewer, **stretch):
            _decide(engine, prop, reviewer, "undo")


def render_harmonization_tab(overview: dict[str, Any]) -> None:
    """Read-only summary of the last harmonization run; the mapping itself is reviewed on the ingest page."""
    hm = overview.get("latest_harmonization")
    if not hm:
        st.info("Chưa có lần harmonize nào. Nạp dữ liệu ở trang **Nạp & Harmonize**.")
        return
    st.caption(f"Run `{str(hm.get('harmonization_id'))[:8]}` · nguồn `{hm.get('source_name')}` · chế độ `{hm.get('mode')}` · trạng thái **{hm.get('status')}**")
    st.caption(f"System-1: `{hm.get('system1_backend') or '-'}` · System-2 (LLM): `{hm.get('system2_backend') or '-'}` · người duyệt: `{hm.get('reviewer') or '-'}`")
    counts = hm.get("cdm_counts") or {}
    if counts:
        st.dataframe(pd.DataFrame([{"Bảng CDM": k, "Số dòng": int(v)} for k, v in counts.items()]), hide_index=True, **st_stretch_kwargs())
    st.caption("Duyệt/sửa ánh xạ cột được thực hiện ở trang **Nạp & Harmonize** (bước 3).")
