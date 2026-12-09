"""Shared theme-aware CSS, responsive layout helpers, and HTML components."""
from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

_VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
_VALID_STATUSES = {"done", "running", "pending", "idle", "warning", "error"}


def st_stretch_kwargs() -> dict[str, Any]:
    parts = [int(p) for p in st.__version__.split(".")[:2] if p.isdigit()]
    return {"width": "stretch"} if tuple(parts) >= (1, 50) else {"use_container_width": True}


def format_ts_vn(value: object, fmt: str = "%H:%M:%S") -> str:
    fallback = "--:--" if fmt == "%H:%M" else "--:--:--"
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return fallback
    try:
        if isinstance(value, pd.Timestamp):
            dt = value.to_pydatetime()
        elif isinstance(value, datetime):
            dt = value
        else:
            parsed = pd.to_datetime(value, errors="coerce", utc=True)
            if pd.isna(parsed):
                return html.escape(str(value)[:8])
            dt = parsed.to_pydatetime()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(_VN_TZ).strftime(fmt)
    except Exception:
        return fallback


def inject_styles() -> None:
    st.html(
        """<style>
        .block-container, [data-testid="stMainBlockContainer"] { padding-top: 4.0rem; padding-bottom: 1.5rem; }
        [data-testid="stAppDeployButton"], [data-testid="stDeployButton"] { display: none; }
        [data-testid="stSidebar"] { min-width: 195px !important; max-width: 220px !important; }
        [data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: 1rem; }
        [data-testid="stSidebarNav"] { padding: 0.25rem 0 0.5rem 0; }
        [data-testid="stSidebarNav"] a { border-radius: 0.45rem; padding: 0.35rem 0.65rem; margin-bottom: 0.15rem; }
        [data-testid="stButton"] button, [data-testid="stPopover"] button { white-space: nowrap; }
        [data-testid="stMetricValue"] { font-size: 1.45rem; line-height: 1.25; }
        [data-testid="stMetricLabel"] p { font-size: 0.82rem; }
        .dq-kpi-sub { min-height: 2.35rem; display: flex; align-items: center; font-size: 0.78rem; opacity: 0.72; line-height: 1.25; }
        .dq-stepper { display: grid; gap: 0.55rem; margin: 0.35rem 0 0.85rem 0; }
        .dq-stepper.cols-6 { grid-template-columns: repeat(6, minmax(0, 1fr)); }
        .dq-stepper.cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        @media (max-width: 900px) { .dq-stepper.cols-6, .dq-stepper.cols-3 { grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); } }
        .dq-step-card {
            background: var(--secondary-background-color, rgba(128,128,128,0.08));
            color: var(--text-color, inherit); border: 1px solid rgba(128,128,128,0.22);
            border-top: 3px solid rgba(128,128,128,0.45); border-radius: 0.55rem;
            padding: 0.55rem 0.7rem; display: flex; flex-direction: column; gap: 0.2rem; min-width: 0;
        }
        .dq-step-card.status-done { border-top-color: #16a34a; }
        .dq-step-card.status-running { border-top-color: #2563eb; }
        .dq-step-card.status-pending, .dq-step-card.status-idle { opacity: 0.85; }
        .dq-step-card.status-warning { border-top-color: #d97706; }
        .dq-step-card.status-error { border-top-color: #dc2626; }
        .dq-step-head { display: flex; align-items: center; gap: 0.35rem; font-size: 0.75rem; font-weight: 600; opacity: 0.9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .dq-step-dot { width: 8px; height: 8px; border-radius: 999px; flex: 0 0 auto; background: rgba(128,128,128,0.55); }
        .status-done .dq-step-dot { background: #16a34a; }
        .status-running .dq-step-dot { background: #2563eb; animation: dq-pulse 1.5s infinite; }
        .status-warning .dq-step-dot { background: #d97706; }
        .status-error .dq-step-dot { background: #dc2626; }
        @keyframes dq-pulse { 0% { box-shadow: 0 0 0 0 rgba(37,99,235,0.55); } 70% { box-shadow: 0 0 0 6px rgba(37,99,235,0); } 100% { box-shadow: 0 0 0 0 rgba(37,99,235,0); } }
        .dq-step-metric { font-size: 1.0rem; font-weight: 700; line-height: 1.25; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .dq-step-sub { font-size: 0.73rem; opacity: 0.72; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .dq-log-console {
            background: var(--secondary-background-color, rgba(128,128,128,0.06));
            color: var(--text-color, inherit); border: 1px solid rgba(128,128,128,0.24); border-radius: 0.55rem;
            max-height: 220px; overflow-y: auto; padding: 0.45rem 0.65rem;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 0.78rem; line-height: 1.45;
        }
        .dq-log-row { display: flex; align-items: baseline; gap: 0.5rem; padding: 0.22rem 0; border-bottom: 1px solid rgba(128,128,128,0.12); }
        .dq-log-row:last-child { border-bottom: none; }
        .dq-log-ts { opacity: 0.68; flex: 0 0 auto; font-variant-numeric: tabular-nums; }
        .dq-log-src { font-weight: 600; opacity: 0.85; flex: 0 0 auto; }
        .dq-log-msg { min-width: 0; overflow-wrap: anywhere; }
        .dq-log-empty { padding: 0.85rem 0.5rem; text-align: center; opacity: 0.65; }
        .dq-badge {
            display: inline-flex; align-items: center; justify-content: center;
            padding: 0.08rem 0.42rem; border-radius: 999px; font-size: 0.67rem; font-weight: 700;
            letter-spacing: 0.03em; text-transform: uppercase; line-height: 1.35; flex: 0 0 auto; border: 1px solid transparent;
        }
        .dq-badge-info { background: rgba(37,99,235,0.14); color: #3b82f6; border-color: rgba(37,99,235,0.32); }
        .dq-badge-ok { background: rgba(22,163,74,0.15); color: #16a34a; border-color: rgba(22,163,74,0.35); }
        .dq-badge-warn, .dq-badge-warning { background: rgba(217,119,6,0.15); color: #d97706; border-color: rgba(217,119,6,0.35); }
        .dq-badge-error { background: rgba(220,38,38,0.15); color: #ef4444; border-color: rgba(220,38,38,0.35); }
        .dq-badge-review { background: rgba(147,51,234,0.15); color: #a855f7; border-color: rgba(147,51,234,0.35); }
        .dq-drawer-header {
            display: flex; align-items: center; justify-content: space-between; padding: 0.45rem 0.7rem;
            background: var(--secondary-background-color, rgba(128,128,128,0.08));
            border: 1px solid rgba(128,128,128,0.22); border-radius: 0.5rem; font-weight: 600; font-size: 0.9rem;
        }
        .dq-chip-bar {
            display: flex; align-items: center; justify-content: space-between; gap: 0.35rem;
            padding: 0.4rem 0.6rem; margin: 0.25rem 0 0.45rem 0;
            background: var(--secondary-background-color, rgba(128,128,128,0.07));
            border: 1px solid rgba(128,128,128,0.2); border-radius: 0.45rem; font-size: 0.78rem; font-weight: 600; white-space: nowrap;
        }
        .dq-rule-meta { display: flex; align-items: center; gap: 0.4rem; margin: -0.35rem 0 0.45rem 0; font-size: 0.75rem; min-width: 0; }
        .dq-rule-desc { opacity: 0.72; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
        </style>"""
    )


def render_stepper(stages: list[dict], cols: int = 6) -> None:
    col_cls = "cols-3" if cols == 3 else "cols-6"
    cards: list[str] = []
    for stage in stages:
        raw = str(stage.get("status", "pending")).lower().strip()
        status = raw if raw in _VALID_STATUSES else "pending"
        sub_raw = stage.get("sub")
        sub_html = f'<div class="dq-step-sub">{html.escape(str(sub_raw))}</div>' if sub_raw else ""
        cards.append(
            f'<div class="dq-step-card status-{status}">'
            f'<div class="dq-step-head"><span class="dq-step-dot"></span><span>{html.escape(str(stage.get("label", "")))}</span></div>'
            f'<div class="dq-step-metric">{html.escape(str(stage.get("metric", "-")))}</div>{sub_html}</div>'
        )
    st.html(f'<div class="dq-stepper {col_cls}">{"".join(cards)}</div>')


def _badge_class(level: str) -> str:
    norm = level.upper().strip()
    if norm in ("ERROR", "ERR", "CRITICAL", "FATAL"):
        return "dq-badge-error"
    if norm in ("WARN", "WARNING"):
        return "dq-badge-warn"
    return "dq-badge-review" if norm == "REVIEW" else "dq-badge-info"


def render_log_console(events_df: pd.DataFrame | None) -> None:
    if events_df is None or events_df.empty:
        st.html('<div class="dq-log-console"><div class="dq-log-empty">Chưa có sự kiện log nào được ghi nhận.</div></div>')
        return
    rows = [
        '<div class="dq-log-row">'
        f'<span class="dq-log-ts">{html.escape(format_ts_vn(r.get("ts")))}</span>'
        f'<span class="dq-badge {_badge_class(lvl)}">{html.escape(lvl)}</span>'
        f'<span class="dq-log-src">[{html.escape(str(r.get("source", "-") or "-"))}]</span>'
        f'<span class="dq-log-msg">{html.escape(str(r.get("message", "") or ""))}</span></div>'
        for _, r in events_df.iterrows()
        for lvl in (str(r.get("level", "INFO") or "INFO").upper().strip(),)
    ]
    st.html(f'<div class="dq-log-console">{"".join(rows)}</div>')
