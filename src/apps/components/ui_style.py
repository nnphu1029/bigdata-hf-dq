"""Shared theme-aware CSS, responsive layout helpers, and HTML components."""
from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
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


def style_chart(fig: go.Figure, *, height: int, margin: dict, **kwargs: Any) -> None:
    """Keep Plotly text theme-aware and preserve per-chart axis settings."""
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Source Sans, sans-serif", size=13),
        hoverlabel=dict(font_size=14, align="left"),
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="center", x=0.5, font_size=13),
        height=height, margin=margin, **kwargs,
    )
    fig.update_xaxes(automargin=True, zeroline=False, gridcolor="rgba(137,155,173,.22)")
    fig.update_yaxes(automargin=True, zeroline=False, gridcolor="rgba(137,155,173,.22)")


def inject_styles() -> None:
    st.html(
        """<style>
        .stApp {
            --dq-accent: #08786f;
            --dq-ink: light-dark(#05685f, #63dfca);
            --dq-text: light-dark(#162e40, #e5eef7);
            --dq-muted: light-dark(#536879, #aebfd0);
            --dq-panel: light-dark(#fff, #1a2431);
            --dq-canvas: light-dark(#f4f7fa, #101722);
            --dq-line: light-dark(#dce5ec, #324152);
            --dq-wash: color-mix(in srgb, var(--dq-ink) 7%, var(--dq-panel));
            --dq-shadow: 0 3px 10px #082d4610, 0 1px 2px #082d4605;
            background: var(--dq-canvas); color: var(--dq-text);
        }
        [data-testid="stMainBlockContainer"] {
            padding: 3.8rem clamp(1rem, 3vw, 4rem) 2rem;
            max-width: 1560px;
        }
        [data-testid="stAppDeployButton"], [data-testid="stDeployButton"],
        [data-testid="stSidebarResizeHandle"], [data-testid="stSidebarNavSeparator"] { display: none; }
        [data-testid="stHeader"] { background: var(--dq-canvas); }
        /* Streamlit keeps the expand control inside the main header, above the rail. */
        [data-testid="stHeader"]:has([data-testid="stExpandSidebarButton"]) { z-index: 999992; }
        [data-testid="stSidebar"] {
            --nav-width: 215px;
            width: var(--nav-width) !important; min-width: var(--nav-width) !important;
            max-width: var(--nav-width) !important; border: 0;
            background: var(--dq-panel); box-shadow: 1px 0 var(--dq-line);
        }
        [data-testid="stSidebar"][data-collapsed="true"] {
            --nav-width: 68px;
            transform: none !important; margin-left: 0 !important; left: 0 !important;
            visibility: visible !important; overflow: visible !important;
        }
        /* The non-shrinking sidebar leaves the flex sibling exactly 100% - 68px. */
        [data-testid="stAppViewContainer"] > div:has(> [data-testid="stMain"]) {
            flex: 1 1 0; min-width: 0;
        }
        [data-testid="stSidebar"] [data-testid="stSidebarContent"] {
            display: flex; flex-direction: column; scrollbar-gutter: auto;
            width: 100%; padding: 0 12px; transform: none;
        }
        [data-collapsed="true"] [data-testid="stSidebarContent"] { overflow: visible; }
        [data-testid="stSidebarHeader"] {
            height: 68px; min-height: 68px; margin-bottom: 12px; align-items: center;
            border-bottom: 1px solid var(--dq-line);
        }
        [data-collapsed="false"] [data-testid="stSidebarHeader"]::before {
            content: "MedHarmoniQ"; white-space: nowrap; padding-left: 39px;
            font-size: 1.13rem; font-weight: 700; line-height: 34px; letter-spacing: -0.025em;
            background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='9' fill='%2308786f'/%3E%3Cpath d='M5 17h6l3-9 4 16 3-10 2 3h4' fill='none' stroke='white' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E") no-repeat left center / 32px;
        }
        [data-testid="stSidebarCollapseButton"] {
            opacity: 1 !important; visibility: visible !important; margin: 0 !important; padding: 0;
        }
        [data-testid="stSidebarCollapseButton"] button, [data-testid="stExpandSidebarButton"] {
            width: 36px; height: 36px; margin: 0; padding: 0;
            display: grid; place-items: center; border-radius: 10px; background: var(--dq-canvas);
        }
        [data-testid="stHeader"] [data-testid="stExpandSidebarButton"] {
            position: fixed; left: 16px; top: 16px; z-index: 1;
        }
        [data-testid="stSidebarNavItems"] { display: grid; gap: 6px; padding: 0; overflow: visible; }
        [data-testid="stSidebarNav"] a {
            display: flex; align-items: center; gap: 10px;
            border-radius: 11px; height: 44px; padding: 0 12px; margin: 0;
            color: var(--dq-muted); transition: background .16s, color .16s;
        }
        [data-testid="stSidebarNav"] a > span:first-child { display: grid; place-items: center; width: 22px; }
        [data-testid="stSidebarNav"] a span { color: inherit; }
        [data-testid="stSidebarNav"] a [data-testid="stIconMaterial"] { font-size: 21px !important; }
        [data-testid="stSidebarNav"] a p { font-size: 0.94rem; font-weight: 550; }
        [data-testid="stSidebarNav"] a:hover, [data-testid="stSidebarCollapseButton"] button:hover,
        [data-testid="stExpandSidebarButton"]:hover { background: var(--dq-wash); color: var(--dq-ink); }
        [data-testid="stSidebarNav"] a[aria-current="page"] {
            background: var(--dq-accent); color: white; box-shadow: 0 3px 8px #08786f25;
        }
        [data-collapsed="true"] [data-testid="stSidebarNav"] a {
            position: relative; width: 44px; padding: 0; justify-content: center; overflow: visible;
        }
        /* Reuse the original link label as a tooltip and keep its accessible name. */
        [data-collapsed="true"] [data-testid="stSidebarNav"] a > span[label] {
            position: absolute; left: 62px; width: max-content; max-width: none;
            opacity: 0; pointer-events: none; transition: opacity .14s;
            background: #142e41; color: white; border-radius: 8px; padding: 6px 12px; box-shadow: var(--dq-shadow);
        }
        [data-collapsed="true"] [data-testid="stSidebarNav"] a:is(:hover,:focus-visible) > span[label] { opacity: 1; }
        [data-testid="stSidebarUserContent"] {
            margin-top: auto; padding: 18px 0 24px; border-top: 1px solid var(--dq-line);
        }
        .dq-db-status { display: flex; align-items: center; gap: 12px; justify-content: center; }
        .dq-db-full { display: grid; font-size: .92rem; }
        .dq-db-full small { color: var(--dq-muted); font-size: .82rem; }
        [data-collapsed="true"] .dq-db-full { display: none; }
        .dq-db-dot {
            width: 9px; height: 9px; border-radius: 50%; background: var(--dot);
            box-shadow: 0 0 0 4px color-mix(in srgb, var(--dot) 14%, transparent);
        }
        .dq-db-ok { --dot: #11b681; }
        .dq-db-warn { --dot: #d97706; }
        .dq-db-err { --dot: #dc2626; }
        @media (prefers-reduced-motion: no-preference) {
            [data-testid="stSidebar"] { transition: width .2s, min-width .2s, max-width .2s !important; }
        }
        @media (max-width: 768px) {
            [data-testid="stSidebar"][data-collapsed="true"] { position: fixed !important; height: 100dvh !important; }
            [data-testid="stSidebar"][data-collapsed="true"] + div {
                position: relative; margin-left: 68px; width: calc(100% - 68px);
            }
        }
        .stMain h1, .dq-title {
            font-size: clamp(1.35rem, 1.9vw, 1.8rem); font-weight: 700; line-height: 1.25; padding: 0;
        }
        .dq-title { display: flex; align-items: center; flex-wrap: wrap; gap: 0.6rem; }
        .stMain h3 { font-size: 1.25rem; padding: 0.4rem 0 0; }
        .stMain hr { margin: 0.4rem 0; }
        .stMain [data-testid="stButton"] button { white-space: normal; height: auto; }
        .stMain [data-testid="stButton"] button[kind="primary"]:enabled {
            background-color: var(--dq-accent); border-color: var(--dq-accent); color: white;
        }
        .stMain [data-testid="stButton"] button[kind="primary"]:enabled:hover { background-color: #065e57; }
        .stMain [data-testid="stButton"] button[kind="secondary"]:enabled:hover {
            color: var(--dq-ink); border-color: var(--dq-accent);
        }
        .stMain [role="tab"][aria-selected="true"] { color: var(--dq-ink); }
        .stMain [role="tab"][aria-selected="true"] p { font-weight: 600; }
        .stMain [role="tab"] .react-aria-SelectionIndicator,
        .stMain [data-testid="stMultiSelect"] [data-tag],
        .st-key-dq_drawer label[data-selected="true"]:has([role="switch"]) > div:first-of-type {
            background-color: var(--dq-accent);
        }
        .stMain [data-testid="stMetricValue"] { font-size: 1.6rem; font-weight: 650; line-height: 1.25; }
        .stMain [data-testid="stMetric"], .dq-step-card { font-variant-numeric: tabular-nums; }
        .stMain [class*="st-key-dq_kpi_"], .stMain .st-key-dq_drawer { gap: 0.45rem; }
        .dq-kpi-sub {
            min-height: 2.5rem; display: flex; align-items: center; font-size: 0.82rem;
            color: var(--dq-muted); line-height: 1.3;
        }
        .st-key-dash_kpi_open_review button { color: var(--dq-ink); }
        .dq-stepper { display: grid; gap: 0.6rem; }
        .dq-stepper.cols-6 { grid-template-columns: repeat(6, minmax(0, 1fr)); }
        .dq-stepper.cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        @media (max-width: 1250px) {
            .dq-stepper.cols-6 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        }
        @media (min-width: 641px) and (max-width: 1150px) {
            [data-testid="stHorizontalBlock"]:has(.dq-title) {
                display: grid; grid-template-columns: 1fr 1fr 1.35fr 4rem; gap: 0.6rem;
            }
            [data-testid="stHorizontalBlock"]:has(.dq-title) > [data-testid="stColumn"] { width: 100%; }
            [data-testid="stHorizontalBlock"]:has(.dq-title) > [data-testid="stColumn"]:first-child {
                grid-column: 1 / -1;
            }
            .stMain [data-testid="stMetricLabel"] p { white-space: normal; }
            .stMain [class*="st-key-dq_kpi_"] [data-testid="stMetricLabel"] { min-height: 2.5rem; }
            .stMain [data-testid="stMetricValue"] { font-size: 1.25rem; }
            .stMain [data-testid="stHorizontalBlock"]:has([data-testid="stPlotlyChart"]):not(:has(.st-key-dq_drawer)) {
                display: grid; grid-template-columns: 100%;
            }
            .stMain [data-testid="stHorizontalBlock"]:has([data-testid="stPlotlyChart"]) > [data-testid="stColumn"] {
                width: 100%;
            }
        }
        @media (max-width: 1150px) {
            [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-dq_drawer) {
                flex-direction: column-reverse;
            }
            [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-dq_drawer) > [data-testid="stColumn"] {
                width: 100%; flex: auto;
            }
        }
        @media (max-width: 600px) {
            .dq-stepper.cols-6, .dq-stepper.cols-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        }
        .dq-step-card {
            --stage: #8796a6;
            background: color-mix(in srgb, var(--stage) 7%, transparent);
            border: 1px solid color-mix(in srgb, var(--stage) 26%, transparent);
            border-radius: 0.7rem; padding: 0.75rem; display: flex; flex-direction: column;
            gap: 0.2rem; min-width: 0; overflow-wrap: anywhere;
        }
        .dq-step-card.status-done { --stage: #0d9488; }
        .dq-step-card.status-running { --stage: #3781ed; }
        .dq-step-card.status-warning { --stage: #df931a; }
        .dq-step-card.status-error { --stage: #e34852; }
        .dq-step-head { display: flex; align-items: center; gap: 0.45rem; font-size: 0.84rem; font-weight: 600; }
        .dq-step-dot {
            width: 8px; height: 8px; border-radius: 50%; flex: none; background: var(--stage);
            box-shadow: 0 0 0 3px color-mix(in srgb, var(--stage) 14%, transparent);
        }
        @media (prefers-reduced-motion: no-preference) {
            .status-running .dq-step-dot { animation: dq-pulse 1.5s infinite; }
        }
        @keyframes dq-pulse { 0% { box-shadow: 0 0 0 0 rgba(37,99,235,0.55); } 80% { box-shadow: 0 0 0 6px rgba(37,99,235,0); } }
        .dq-step-metric { font-size: 1.09rem; font-weight: 700; line-height: 1.3; }
        .dq-step-sub { font-size: 0.8rem; opacity: 0.78; }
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
            --tone: #64748b;
            display: inline-flex; align-items: center; padding: 0.16rem 0.52rem; border-radius: 999px;
            font-size: 0.72rem; font-weight: 700; letter-spacing: 0.025em; text-transform: uppercase;
            line-height: 1.35; background: color-mix(in srgb, var(--tone) 11%, transparent);
            color: color-mix(in srgb, currentColor 56%, var(--tone));
        }
        .dq-badge-info { --tone: #2563eb; }
        .dq-badge-ok { --tone: #059669; }
        .dq-badge-warn, .dq-badge-warning { --tone: #d97706; }
        .dq-badge-error { --tone: #dc2626; }
        .dq-badge-review { --tone: #9333ea; }
        .dq-drawer-header { font-weight: 700; font-size: 1.16rem; }
        .st-key-dq_drawer [data-testid="stVerticalBlock"] { gap: 0.7rem; }
        .st-key-dq_drawer [data-testid="stAlert"] p { font-size: 0.91rem; line-height: 1.4; }
        .st-key-dq_drawer [data-testid="stAlertContainer"] { padding: 0.7rem; }
        .dq-chip-bar {
            display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
            gap: 0.2rem; padding: 0.6rem 0.25rem; background: var(--dq-wash); border-radius: 0.6rem;
            font-size: 0.8rem; line-height: 1.25; text-align: center;
        }
        .dq-chip-bar b { display: block; font-size: 1.12rem; }
        .dq-rule-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 0.4rem; font-size: 0.81rem; }
        .dq-rule-table { font-size: 0.78rem; overflow-wrap: anywhere; opacity: 0.8; }
        .dq-rule-desc { width: 100%; opacity: 0.8; overflow-wrap: anywhere; }
        .dq-preview { max-height: 17rem; overflow: auto; border: 1px solid var(--dq-line); border-radius: 0.6rem; }
        .dq-preview table { table-layout: fixed; width: 100%; font-size: 0.86rem; border-collapse: collapse; }
        .dq-preview th, .dq-preview td { text-align: left; padding: 0.5rem; overflow-wrap: anywhere; }
        .dq-preview th:first-child { width: 44%; }
        .dq-preview th { background: var(--dq-wash); }
        .dq-preview td { border-top: 1px solid var(--dq-line); }
        .dq-preview td:last-child { background: rgba(13,148,136,0.09); font-weight: 600; }
        .dq-preview small { display: block; opacity: 0.78; }
        .stMain [data-testid="stButton"] button, .stMain [data-testid="stPopover"] button {
            border-radius: 10px; transition: background-color .15s, box-shadow .15s, border-color .15s;
        }
        .stMain button[kind="primary"]:enabled { box-shadow: 0 3px 8px #08786f20; }
        .stMain [data-testid="stButton"] p, .stMain [role="tab"] p { font-weight: 550; font-size: .94rem; }
        .stMain [data-testid="stCaptionContainer"] { opacity: 1; }
        .stMain [data-testid="stCaptionContainer"] p { color: var(--dq-muted); }
        .stMain :is(.st-key-dq_ingest, .st-key-dq_empty_state, .st-key-dq_drawer,
            [class*="st-key-dq_kpi_"], [class*="st-key-dq_chart_"], .stPrintBorderedColumn) {
            background: var(--dq-panel); border: 1px solid var(--dq-line); border-radius: 16px;
            box-shadow: var(--dq-shadow);
        }
        .stMain :is([data-testid="stButton"], [data-testid="stPopover"]) button[kind="secondary"]:enabled,
        .stMain [data-testid="stExpander"] details {
            background-color: var(--dq-panel); border-color: var(--dq-line);
        }
        .stMain [data-testid="stExpander"] details { border-radius: 12px; }
        .stMain [data-testid="stExpander"] summary:hover { background: var(--dq-wash); color: var(--dq-ink); }
        .stMain [data-testid="stMetricValue"] { color: var(--dq-text); }
        .stMain .st-key-dq_kpi_1 [data-testid="stMetricValue"] { color: var(--dq-ink); }
        .stMain .st-key-dash_kpi_open_review button[kind="secondary"]:enabled { background: var(--dq-wash); }
        .stMain [data-testid="stMetricLabel"] p { color: var(--dq-muted); opacity: 1; font-weight: 550; }
        .stMain [data-testid="stMetricLabel"] { opacity: 1; }
        .stMain .st-key-dq_drawer { border-top: 3px solid var(--dq-accent); }
        .st-key-dq_drawer [data-testid="stExpander"] summary p,
        .st-key-dq_drawer [data-testid="stToggle"] p { font-weight: 600; overflow-wrap: anywhere; }
        .st-key-dq_drawer .dq-rule-meta { padding-bottom: 10px; border-bottom: 1px solid var(--dq-line); }
        .st-key-dq_drawer .dq-rule-desc { color: var(--dq-muted); opacity: 1; font-size: .86rem; }
        .dq-preview thead { position: sticky; top: 0; background: var(--dq-panel); }
        .dq-chip-bar b { color: var(--dq-ink); font-variant-numeric: tabular-nums; }
        .stMain :is(.st-key-dq_next,.st-key-dq_review_next) {
            border: 1px solid color-mix(in srgb, var(--dq-ink) 25%, var(--dq-panel));
            background: var(--dq-wash); border-radius: 14px; padding: .7rem 1rem;
        }
        :is(.st-key-dq_next,.st-key-dq_review_next) strong { color: var(--dq-ink); }
        .stMain .st-key-dq_workspace, .st-key-dq_workspace [data-testid="stVerticalBlock"] { gap: .65rem; }
        .st-key-dq_workspace .dq-chip-bar { gap: .7rem; padding: 0; background: none; }
        .st-key-dq_workspace .dq-chip-bar span {
            background: var(--dq-panel); border: 1px solid var(--dq-line); border-radius: 12px;
            display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: .55rem;
            color: var(--dq-muted); font-size: .95rem; padding: .7rem .25rem;
        }
        .st-key-dq_workspace .dq-chip-bar b { font-size: 1.4rem; }
        .stMain :is(.st-key-dq_master, .st-key-dq_detail) {
            background: var(--dq-panel); border: 1px solid var(--dq-line);
            border-radius: 16px; padding: 1.1rem; box-shadow: var(--dq-shadow);
        }
        .st-key-dq_detail .dq-rule-meta strong { font-size: 1.05rem; overflow-wrap: anywhere; flex-basis: 100%; }
        .st-key-dq_detail .dq-badge { font-size: .79rem; }
        .st-key-dq_detail .dq-preview { max-height: 13rem; }
        .st-key-dq_detail .dq-preview th:first-child { width: 28%; }
        .st-key-dq_detail .dq-preview table { font-size: .96rem; }
        .st-key-dq_detail .dq-preview th, .st-key-dq_detail .dq-preview td { padding: .65rem .8rem; }
        .st-key-dq_detail button { min-height: 44px; }
        .st-key-dq_queue [role="radiogroup"] { gap: .45rem; }
        .st-key-dq_queue [role="radiogroup"] > div { width: 100%; min-width: 0; }
        .st-key-dq_workspace [data-testid="stProgressBarTrack"] { background: var(--dq-line); }
        .st-key-dq_detail .dq-preview .dq-clinical { display: inline-block; }
        .st-key-dq_queue [role="radiogroup"] label {
            padding: .65rem .5rem; margin: 0; border-radius: 10px;
            border: 1px solid var(--dq-line); width: 100%; align-items: center;
        }
        .st-key-dq_queue [role="radiogroup"] label:is(:hover,:has(input:checked)) {
            background: var(--dq-wash); border-color: var(--dq-accent);
        }
        .st-key-dq_queue [role="radiogroup"] p { overflow-wrap: anywhere; font-size: .9rem; line-height: 1.6; }
        .st-key-dq_workspace [role="progressbar"] > div > div { background: var(--dq-accent); }
        @media (max-width: 900px) {
            .st-key-dq_workspace .dq-chip-bar { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        }
        .stMain .st-key-dq_empty_state {
            width: min(100%, 680px); margin: clamp(1rem, 9vh, 6rem) auto 0;
            padding: clamp(1.25rem, 4vw, 3rem); text-align: center; gap: .85rem;
            background: linear-gradient(170deg, var(--dq-wash), transparent 54%), var(--dq-panel);
            box-shadow: 0 12px 42px #092c4610;
        }
        .st-key-dq_empty_state [data-testid="stHeaderActionElements"] { display: none; }
        .st-key-dq_empty_state h3 { text-align: center; font-size: clamp(1.3rem, 2vw, 1.65rem); line-height: 1.25; padding: 0; }
        .st-key-dq_empty_state [data-testid="stCaptionContainer"] p {
            text-align: center; font-size: 1rem; max-width: 28rem; margin-inline: auto; line-height: 1.55;
        }
        .st-key-dash_cta_goto_ingest { margin-inline: auto; }
        .st-key-dash_cta_goto_ingest button { padding: .65rem 1.35rem; }
        .dq-empty-icon {
            width: 72px; height: 72px; border-radius: 22px; margin: 0 auto 18px;
            display: grid; place-items: center; color: var(--dq-ink); background: var(--dq-wash);
            border: 1px solid color-mix(in srgb, var(--dq-ink) 20%, transparent);
        }
        .dq-empty-icon::before {
            content: ""; width: 40px; height: 40px; background: currentColor;
            mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40' fill='none' stroke='black' stroke-width='2.2'%3E%3Cellipse cx='20' cy='10' rx='13' ry='5'/%3E%3Cpath d='M7 10v20a13 5 0 0 0 26 0V10M7 20a13 5 0 0 0 26 0'/%3E%3C/svg%3E") center / contain;
        }
        .stMain .dq-route {
            display: grid; grid-template-columns: repeat(4, 1fr);
            padding: 0; margin: 1rem 0; color: var(--dq-muted);
        }
        .stMain .dq-route li {
            position: relative; display: grid; justify-items: center; gap: .45rem;
            margin: 0; padding: 0; font-size: .91rem; font-weight: 550;
        }
        .dq-route li + li::before {
            content: ""; position: absolute; right: calc(50% + 21px); top: 15px;
            width: calc(100% - 42px); height: 2px; background: var(--dq-line);
        }
        .dq-route b, .stMain [class*="st-key-ingest_wizard_step_btn_"] strong {
            display: inline-grid; place-items: center; border-radius: 50%; width: 30px; height: 30px;
            background: var(--dq-canvas); border: 1px solid var(--dq-line); font-variant-numeric: tabular-nums;
        }
        .dq-route li[aria-current="step"] { color: var(--dq-ink); }
        .dq-route li[aria-current="step"] b { background: var(--dq-accent); color: white; border: none; }
        .stMain [class*="st-key-ingest_wizard_step_btn_"] button { min-height: 60px; border-radius: 13px; }
        .stMain [class*="st-key-ingest_wizard_step_btn_"] strong { margin-right: 8px; }
        .stMain [class*="st-key-ingest_wizard_step_btn_"] button[kind="primary"] strong {
            background: white; border: none; color: var(--dq-accent);
        }
        .stMain [class*="st-key-ingest_wizard_step_btn_"] button:disabled {
            background: var(--dq-panel); border: 1px solid var(--dq-line); color: var(--dq-muted); opacity: 1;
        }
        .st-key-dq_ingest { padding: clamp(1rem, 2vw, 2rem); }
        .st-key-dq_ingest [data-testid="stVerticalBlock"], .stMain .st-key-dq_ingest { gap: .68rem; }
        .st-key-dq_ingest [role="progressbar"] > div > div { background: var(--dq-accent); }
        .st-key-dq_ingest h3 { padding: 0; font-size: 1.35rem; }
        .stMain [data-testid="stFileUploaderDropzone"] {
            border: 1.5px dashed color-mix(in srgb, var(--dq-ink) 50%, transparent);
            border-radius: 14px; background: var(--dq-wash); transition: background .15s;
            display: flex; flex-direction: column; align-items: center; justify-content: center;
            padding: 2.5rem 1rem; gap: 12px; text-align: center;
        }
        .stMain [data-testid="stFileUploaderDropzone"]::before {
            order: -2; content: "Kéo thả tệp dữ liệu vào đây"; font-size: 1.18rem; font-weight: 650; padding-top: 58px;
            background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48'%3E%3Crect width='48' height='48' rx='14' fill='%230d9488' fill-opacity='.14'/%3E%3Cpath d='M24 29V13m-7 7 7-7 7 7M13 28v4a3 3 0 0 0 3 3h16a3 3 0 0 0 3-3v-4' fill='none' stroke='%2311a698' stroke-width='2.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E") no-repeat top center / 48px;
        }
        .stMain [data-testid="stFileUploaderDropzone"]:hover { background: color-mix(in srgb, var(--dq-ink) 11%, var(--dq-panel)); }
        .stMain [data-testid="stFileUploaderDropzone"] button {
            background: var(--dq-accent); border-color: var(--dq-accent); color: white; padding-inline: 22px;
        }
        .stMain [data-testid="stFileUploaderDropzoneInstructions"] {
            flex: 0 0 auto; order: -1; color: var(--dq-muted);
        }
        .dq-source { color: var(--dq-ink); font-weight: 600; overflow-wrap: anywhere; }
        .dq-source .dq-badge { margin-right: 6px; }
        .stMain [data-testid="stDataFrame"] { border-radius: 10px; overflow: hidden; }
        @media (max-width: 900px) {
            .stMain [data-testid="stHorizontalBlock"]:has(.st-key-ingest_wizard_step_btn_1) {
                display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem;
            }
            .stMain [data-testid="stHorizontalBlock"]:has(.st-key-ingest_wizard_step_btn_1) > div { width: 100%; min-width: 0; }
            .stMain [class*="st-key-ingest_wizard_step_btn_"] button { min-height: 78px; }
        }
        @media (max-width: 600px) {
            .stMain .dq-route { grid-template-columns: repeat(2, 1fr); gap: 1rem; }
            .dq-route li::before { display: none; }
        }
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
