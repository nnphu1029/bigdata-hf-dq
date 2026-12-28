"""CorrectionAgent entry point: turn issue groups of a DQ run into reviewable proposals."""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from sqlalchemy import text

from .fixers import FIXERS, MANUAL_REASONS, Ctx, FixResult, fetch_rows
from .llm import MAX_SAMPLES, CorrectionLLM, validate_llm_ops
from .models import CDM_TABLES, PK, FixOp, Proposal, validate_proposal_ops
from .preview import render_sql_preview

logger = logging.getLogger(__name__)

RECOMMENDATIONS = {
    "COMPLETENESS": "Đối chiếu hồ sơ nguồn để bổ sung trường bị thiếu.",
    "CONSISTENCY": "Đối chiếu các trường mâu thuẫn với hồ sơ nguồn trước khi chỉnh.",
    "DUPLICATE": "So sánh mã nguồn và thời điểm ghi nhận trước khi hợp nhất bản ghi.",
    "HARMONIZATION": "Kiểm tra mã và đơn vị nguồn rồi cập nhật bảng ánh xạ nếu có căn cứ.",
    "RELATIONSHIP": "Đối chiếu mã người bệnh và liên kết bản ghi với dữ liệu nguồn.",
    "STATISTICAL": "Rà soát bằng chứng bất thường cùng dữ liệu nguồn trước khi quyết định sửa.",
    "TEMPORAL": "Xác nhận các mốc ngày trong hồ sơ nguồn trước khi chỉnh.",
    "VALIDITY": "Đối chiếu giá trị bị gắn cờ và xác nhận giá trị đúng từ nguồn.",
}


def load_group_findings(conn, run_id: str) -> dict[str, dict[str, Any]]:
    """group_id -> {group row, findings[(record_id, evidence)]} for all groups of a run."""
    groups = {r["group_id"]: {**dict(r), "findings": []} for r in conn.execute(text(
        "SELECT group_id, engine, category, issue_type, rule_id, severity, table_name, issue_count "
        "FROM analytics.issue_group WHERE run_id = :r"), {"r": run_id}).mappings()}
    rows = conn.execute(text("""
        SELECT g.group_id, d.record_id, d.evidence_json
        FROM analytics.issue_group g
        JOIN analytics.issue_detail d ON d.run_id = g.run_id
         AND ROW(d.engine, d.category, d.issue_type, d.rule_id, d.severity, d.table_name)
             IS NOT DISTINCT FROM ROW(g.engine, g.category, g.issue_type, g.rule_id, g.severity, g.table_name)
        WHERE g.run_id = :r AND g.engine = 'CUSTOM_SQL'
        ORDER BY g.group_id, d.issue_id"""), {"r": run_id}).mappings()
    for row in rows:
        try:
            rid = int(row["record_id"])
            ev = json.loads(row["evidence_json"] or "{}")
        except (TypeError, ValueError):
            continue
        groups[row["group_id"]]["findings"].append((rid, ev if isinstance(ev, dict) else {}))
    return groups


def _manual(group: dict[str, Any], note: str | None = None) -> Proposal:
    rec = RECOMMENDATIONS.get(group.get("category"), "Đối chiếu bằng chứng với dữ liệu nguồn.")
    if group.get("engine") == "PSI":
        rec = "Kiểm tra thay đổi nguồn và quy trình ghi nhận giữa hai kỳ."
    why = note or MANUAL_REASONS.get(group["rule_id"], "Không đủ căn cứ trong dữ liệu để agent tự đề xuất giá trị đúng.")
    return Proposal(group["group_id"], group["rule_id"], str(group.get("table_name") or "").lower(), rec,
                    explanation=f"Cần người duyệt xử lý thủ công. {why}", fix_type="MANUAL", confidence=0.0, risk="high",
                    source="none", finding_count=len(group.get("findings", [])) or int(group.get("issue_count") or 0))


def _to_proposal(group: dict[str, Any], table: str, res: FixResult) -> Proposal:
    n = len(group["findings"])
    if not res.ops:
        return _manual(group, f"Agent đã thử nhưng không có dòng nào đủ căn cứ để sửa tự động. {res.explanation}")
    rec = f"{res.recommendation} ({len({(o.table, o.record_id) for o in res.ops})}/{n} bản ghi)"
    return Proposal(group["group_id"], group["rule_id"], table, rec, res.explanation, res.fix_type,
                    res.confidence, res.risk, "rule", res.ops, n)


def build_proposal(conn, group: dict[str, Any], llm: CorrectionLLM | None = None) -> Proposal:
    rule_id, table = group["rule_id"], str(group.get("table_name") or "").lower()
    findings = group.get("findings") or []
    supported_engine = (
        group.get("engine") == "CUSTOM_SQL"
        or (
            group.get("engine") == "SPARK_SQL"
            and callable(getattr(conn, "read_rows", None))
            and callable(getattr(conn, "read_snapshots", None))
        )
    )
    if not supported_engine or table not in CDM_TABLES or not findings:
        return _manual(group)
    fixer = FIXERS.get(rule_id)
    if fixer:
        try:
            prop = _to_proposal(group, table, fixer(Ctx(conn, table, rule_id, findings)))
            # A duplicate issue finding can refer to the same cell multiple times;
            # deduplicate identical operations, but refuse conflicting proposals.
            unique = {}
            for op in prop.ops:
                key = (op.table, op.record_id, op.column if op.kind == "update" else None)
                if key in unique and unique[key] != op:
                    raise ValueError(f"Thay đổi mâu thuẫn trên {key}")
                unique[key] = op
            prop.ops = list(unique.values())
            validate_proposal_ops(prop.ops)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            logger.warning("Unsafe correction rule %s: %s", rule_id, exc)
            prop = _manual(group, f"Quy tắc không đủ điều kiện áp dụng an toàn: {exc}")
    else:
        prop = _manual(group)
    if llm is not None:
        _apply_llm(conn, llm, group, table, prop)
    return prop


def _apply_llm(conn, llm: CorrectionLLM, group: dict[str, Any], table: str, prop: Proposal) -> None:
    samples = [{"record_id": rid, **ev} for rid, ev in group["findings"][:MAX_SAMPLES]]
    # Free-form model-generated clinical values are disabled by default.
    # Opt-in only for synthetic, supervised experiments.
    allow_llm_ops = os.getenv("CORRECTION_ALLOW_LLM_EDITS", "0") == "1"
    draft = None if (allow_llm_ops and not prop.auto_fixable) else {
        "fix_type": prop.fix_type, "recommendation": prop.recommendation
    }
    try:
        if draft is None:
            cols = [c for c in conn_columns(table)]
            advice = llm.advise(rule_id=prop.rule_id, table=table, description=str(group.get("issue_type") or prop.rule_id),
                                samples=samples, draft=None, columns=cols)
        else:
            advice = llm.advise(rule_id=prop.rule_id, table=table, description=str(group.get("issue_type") or prop.rule_id),
                                samples=samples, draft=draft, columns=[])
    except Exception as exc:                       # network/quota/parse errors must never break the DQ run
        logger.warning("LLM correction advice failed for %s: %s", prop.rule_id, exc)
        return
    if advice.explanation:
        # Keep the deterministic explanation; untrusted LLM prose is supplemental.
        prop.explanation += f"\\n\\n(Tham khảo LLM {advice.backend}, chưa xác minh): {advice.explanation}"
    if draft is None and advice.ops:
        ids = {rid for rid, _ in group["findings"]}
        cols = sorted({str(o.get("column")) for o in advice.ops if isinstance(o, dict)})
        try:
            current = fetch_rows(conn, table, sorted(ids), cols)
        except ValueError:
            return
        ops = validate_llm_ops([o for o in advice.ops if isinstance(o, dict)], table, ids, current)
        if ops:
            prop.ops, prop.source, prop.fix_type, prop.risk = ops, "llm", "LLM_SUGGESTED", "high"
            prop.confidence = min(advice.confidence if advice.confidence is not None else 0.5, 0.6)
            prop.recommendation = f"LLM đề xuất sửa {len({o.record_id for o in ops})} bản ghi – cần xem kỹ trước khi duyệt."


def conn_columns(table: str) -> list[str]:
    from hf_omop_demo.schema_spec import SCHEMA_SPEC
    return [c for c in SCHEMA_SPEC[table]["columns"] if c not in (PK[table], "person_id")]


def build_proposals(conn, run_id: str, *, llm: CorrectionLLM | None | bool = True) -> list[Proposal]:
    """Build one Proposal per issue group of ``run_id``. ``llm=True`` → use env config if available."""
    client = CorrectionLLM.from_env() if llm is True else (llm or None)
    out = []
    for group in load_group_findings(conn, run_id).values():
        prop = build_proposal(conn, group, client)
        prop.sql_preview = render_sql_preview(prop.ops) if prop.ops else None
        out.append(prop)
    return out
