"""
CHÍNH SÁCH AGENT: quyết định đề xuất nào được tự động áp dụng, đề xuất nào bắt buộc qua người duyệt.
Chính sách có quyền cao hơn Agent (kể cả Agent LLM sau này): Agent chỉ đề xuất.
Tệp cấu hình: config/agent_policy.json
"""
import json, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "agent_policy.json"

ALL_TEMPLATES = ["DIVIDE_BY_FACTOR", "REINTERPRET_SOURCE_UNIT", "DELETE_DUPLICATE",
                 "REPLACE_CODE", "FLAG_FOR_REVIEW"]

DEFAULT_POLICY = {
    "auto_confidence_threshold": 0.95,
    "auto_templates": ["DIVIDE_BY_FACTOR", "REINTERPRET_SOURCE_UNIT", "DELETE_DUPLICATE"],
    "max_auto_affected_rows": None,   # None = không giới hạn
    "disabled_templates": [],
}


def load_policy():
    pol = dict(DEFAULT_POLICY)
    if CONFIG.exists():
        pol.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    else:
        save_policy(pol)
    return pol


def save_policy(pol):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(pol, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_policy(p, group, policy):
    """Áp chính sách lên một đề xuất của Agent; trả về đề xuất đã chỉnh (needs_human do chính sách quyết định)."""
    out = dict(p)
    tpl = out["fix_template"]
    if tpl in policy["disabled_templates"] and tpl != "FLAG_FOR_REVIEW":
        out.update(fix_template="FLAG_FOR_REVIEW", params={}, sql_preview=None, confidence=0.5, risk="high",
                   explanation=out["explanation"] + " (Mẫu sửa này đang bị tắt theo chính sách: chuyển người duyệt.)")
        tpl = "FLAG_FOR_REVIEW"
    limit = policy.get("max_auto_affected_rows")
    auto_ok = (tpl in policy["auto_templates"]
               and float(out["confidence"]) >= float(policy["auto_confidence_threshold"])
               and (limit is None or group["n_findings"] <= limit))
    out["needs_human"] = not auto_ok
    return out
