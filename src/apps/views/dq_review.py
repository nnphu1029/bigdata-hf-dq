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
from hf_omop_demo.ui_backend import get_job_status, log_event, start_dq_check_async

_SEV_BADGE = {"ERROR": "dq-badge-error", "WARNING": "dq-badge-warn", "REVIEW": "dq-badge-review", "INFO": "dq-badge-info"}
_RISK_BADGE = {"low": "dq-badge-ok", "medium": "dq-badge-warn", "high": "dq-badge-error"}
_RISK_VI = {"low": "rủi ro thấp", "medium": "rủi ro vừa", "high": "rủi ro cao"}
_STATUS_VI = {"pending": "Chờ duyệt", "approved": "Đã duyệt & thực thi",
              "rejected": "Từ chối", "accepted_risk": "Chấp nhận rủi ro (KHÔNG sửa)"}
RERUN_KEY = "dq_rerun_needed"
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


def _flag_rerun() -> None:
    st.session_state[RERUN_KEY] = True


def _render_rerun_banner(engine: Engine) -> None:
    if not st.session_state.get(RERUN_KEY):
        return
    running = get_job_status().get("state") == "running"
    st.warning("Dữ liệu CDM vừa được sửa. Hãy chạy lại kiểm tra để cập nhật số lỗi và Gold Gate.")
    if st.button("▶ Chạy lại kiểm tra", key="drawer_dq_rerun", type="primary", disabled=running, **st_stretch_kwargs()):
        started = start_dq_check_async(engine, trigger_source="after_correction")
        if started:
            st.session_state.pop(RERUN_KEY, None)
        st.toast("Đã bắt đầu chạy lại kiểm tra." if started else "Đang có tiến trình kiểm tra khác.")
        st.rerun()


def _render_preview(prop: pd.Series, ops: list[FixOp]) -> None:
    df = before_after_frame(ops, limit=100)
    n_rows = int(prop["affected_rows"] or 0)
    total = int(prop["issue_count"] or 0)
    st.caption(f"Agent sửa được **{n_rows:,}** bản ghi trong **{total:,}** phát hiện của nhóm này." + (" Hiển thị 100 thay đổi đầu tiên." if len(ops) > 100 else ""))
    left, right = st.columns(2, gap="small")
    with left:
        st.markdown("**Lỗi hiện tại**")
        st.dataframe(df[["Bảng", "ID", "Cột", "Trước (lỗi)"]], hide_index=True, height=min(260, 38 + 35 * len(df)), **st_stretch_kwargs())
    with right:
        st.markdown("**Sau khi agent sửa**")
        st.dataframe(df[["ID", "Cột", "Sau (agent sửa)"]], hide_index=True, height=min(260, 38 + 35 * len(df)), **st_stretch_kwargs())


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
    if done:
        _flag_rerun()
    st.session_state["_dq_bulk_msg"] = (done, fail, errors)


def render_dq_review_tab(engine: Engine, run_id: str | None) -> None:
    stretch = st_stretch_kwargs()
    _render_rerun_banner(engine)
    if not run_id:
        st.info("Chưa có lần kiểm tra hoàn tất nào để xem đề xuất.")
        return
    props = safe_query(_PROPOSAL_SQL, {"run_id": run_id})
    if props is None or props.empty:
        st.info("Lần kiểm tra gần nhất chưa có đề xuất nào.")
        return

    cnt = props["status"].value_counts()
    fixable = int((props["ops_json"].notna() & (props["status"] == "pending")).sum())
    st.html(f'<div class="dq-chip-bar"><span>Chờ: {int(cnt.get("pending", 0))}</span><span>|</span><span>Duyệt & thực thi: {int(cnt.get("approved", 0))}</span>'
            f'<span>|</span><span>Chấp nhận rủi ro: {int(cnt.get("accepted_risk", 0))}</span><span>|</span>'
            f'<span>Từ chối: {int(cnt.get("rejected", 0))}</span><span>|</span><span>Có đề xuất sửa: {fixable}</span></div>')

    st.session_state.setdefault("drawer_reviewer", "bacsi01")
    reviewer = st.text_input("Người duyệt", key="drawer_reviewer").strip()

    if msg := st.session_state.pop("_dq_bulk_msg", None):
        done, fail, errors = msg
        (st.success if not fail else st.warning)(f"Đã áp dụng {done} đề xuất" + (f", {fail} bị chặn: " + "; ".join(errors[:3]) if fail else "."))
    low = props[(props["status"] == "pending") & (props["risk"] == "low") & props["ops_json"].notna()]
    # Bulk approval is deliberately opt-in for synthetic test environments.
    if os.getenv("CORRECTION_ALLOW_BULK", "0") == "1" and len(low) and st.button(f"Duyệt & áp dụng {len(low)} đề xuất rủi ro thấp", key="drawer_dq_bulk", disabled=not reviewer,
                              help="Chỉ các đề xuất agent đánh giá rủi ro thấp; mỗi đề xuất vẫn là một giao dịch riêng, có thể hoàn tác.", **stretch):
        _bulk_low_risk(engine, run_id, props, reviewer)
        st.rerun()

    only_pending = st.toggle("Chỉ hiện chờ duyệt", value=True, key="drawer_review_pending_only")
    vis = props.loc[props["status"] == "pending"] if only_pending else props
    if vis.empty:
        st.info("Không còn đề xuất đang chờ. Hãy chạy kiểm định lại để xác nhận dữ liệu.")
        return
    idx = vis.set_index("group_id")

    def _label(g: str) -> str:
        r = idx.loc[g]
        tag = "tự sửa" if pd.notna(r["ops_json"]) else "thủ công"
        return f"{r['rule_id']} · {r['table_name']} · {int(r['issue_count']):,} · {tag} · [{_STATUS_VI.get(str(r['status']), str(r['status']))}]"

    sel = st.selectbox("Chọn đề xuất", idx.index.tolist(), format_func=_label, key="drawer_review_selected_group")
    if sel not in idx.index:
        return
    prop = idx.loc[sel]
    ops = _ops(prop["ops_json"])
    sev = str(prop["severity"]).upper()
    chips = _badge(_SEV_BADGE.get(sev, "dq-badge-info"), sev)
    if ops:
        risk = str(prop["risk"] or "high")
        chips += _badge(_RISK_BADGE.get(risk, "dq-badge-warn"), _RISK_VI.get(risk, risk)) + _badge("dq-badge-info", f"tin cậy {float(prop['confidence'] or 0):.0%}")
        if str(prop["source"]) == "llm":
            chips += _badge("dq-badge-review", "LLM đề xuất")
    else:
        chips += _badge("dq-badge-warn", "cần xử lý thủ công")
    st.html(f'<div class="dq-rule-meta">{chips}</div>')

    st.markdown(f"**{prop['recommendation']}**")
    if pd.notna(prop["explanation"]) and str(prop["explanation"]).strip():
        st.info(str(prop["explanation"]), icon="🤖")
    if not ops and pd.notna(prop["ops_json"]):
        st.error("Đề xuất cũ không hợp lệ (có thể thiếu snapshot khi xóa trùng). Hãy chạy lại DQ để tạo đề xuất mới.")
    if ops:
        if int(prop["affected_rows"] or 0) < int(prop["issue_count"] or 0):
            st.warning("Đề xuất này chỉ bao phủ một phần lỗi trong nhóm; phải kiểm định lại sau khi áp dụng.")
        _render_preview(prop, ops)
        if pd.notna(prop["sql_preview"]) and str(prop["sql_preview"]).strip():
            with st.expander("Chi tiết kỹ thuật (SQL tương đương)", expanded=False):
                st.code(str(prop["sql_preview"]), language="sql")
                st.caption("Chỉ để tham khảo. Agent thực thi thao tác có cấu trúc, có kiểm tra giá trị cũ và lưu sổ cái trước/sau.")
    if pd.notna(prop["apply_error"]) and str(prop["status"]) == "pending" and str(prop["applied_status"]) == "failed":
        st.warning(f"Lần áp dụng trước bị chặn: {prop['apply_error']}")

    status, applied = str(prop["status"]), str(prop["applied_status"])
    if status == "pending":
        label = "Duyệt & áp dụng" if ops else "Chấp nhận giữ nguyên (CÓ RỦI RO)"
        reason = (st.text_area(
            "Lý do chấp nhận rủi ro hoặc từ chối (bắt buộc khi giữ nguyên)", key=f"manual_reason_{run_id}_{sel}",
            placeholder="Ví dụ: đã đối chiếu nguồn, hiện chưa có bằng chứng xác định giá trị đúng"
        ) if not ops else "")
        b1, b2 = st.columns(2, gap="small")
        ok_btn = b1.button(label, key=f"drawer_approve_{run_id}_{sel}", type="primary",
                           disabled=(not reviewer or (not ops and len(reason.strip()) < 8)), **stretch)
        rej_btn = b2.button("Từ chối", key=f"drawer_reject_{run_id}_{sel}", disabled=not reviewer, **stretch)
        if ok_btn or rej_btn:
            try:
                if ok_btn and ops:
                    res = apply_proposal(engine, run_id, sel, reviewer, "Duyệt trên giao diện")
                    if res.ok:
                        log_event(engine, f"'{reviewer}' duyệt và áp dụng {prop['rule_id']} ({prop['table_name']}): {res.message}", source="review", run_id=run_id)
                        _flag_rerun()
                        st.toast(res.message)
                    else:
                        st.session_state["_dq_apply_err"] = res.message
                else:
                    saved = review_proposal(engine, run_id, sel, reviewer,
                                             "accepted_risk" if ok_btn else "rejected",
                                             reason=reason)
                    if saved:
                        log_event(engine, f"'{reviewer}' {'chấp nhận rủi ro, không sửa' if ok_btn else 'từ chối'} {prop['rule_id']} ({prop['table_name']}).", source="review", run_id=run_id)
                    else:
                        st.session_state["_dq_apply_err"] = "Đề xuất đã được xử lý trước đó hoặc không còn hợp lệ."
            except Exception as exc:
                st.session_state["_dq_apply_err"] = f"Lưu quyết định thất bại: {exc}"
            st.rerun()
        if err := st.session_state.pop("_dq_apply_err", None):
            st.error(err)
    else:
        st.caption(f"Trạng thái: **{_STATUS_VI.get(status, status)}** · Người duyệt: `{prop.get('reviewer') or '-'}`")
        if applied == "applied_partial":
            st.warning("Mới áp dụng một phần thao tác của nhóm. Đây CHƯA phải bằng chứng rằng mọi lỗi trong nhóm đã được giải quyết.")
        if applied == "accepted_risk":
            st.warning("Đã chấp nhận giữ nguyên rủi ro, không có sửa đổi dữ liệu lâm sàng.")
        if err := st.session_state.pop("_dq_apply_err", None):
            st.error(err)
        if applied in {"applied", "applied_partial"} and st.button("↩ Hoàn tác thay đổi", key=f"drawer_rollback_{run_id}_{sel}", disabled=not reviewer, **stretch):
            res = rollback_proposal(engine, run_id, sel, reviewer)
            if res.ok:
                log_event(engine, f"'{reviewer}' hoàn tác {prop['rule_id']} ({prop['table_name']}): {res.message}", level="WARN", source="review", run_id=run_id)
                _flag_rerun()
                st.toast(res.message)
            else:
                st.session_state["_dq_apply_err"] = res.message
            st.rerun()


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
