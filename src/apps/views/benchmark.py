"""Read-only Benchmark evaluation view for Scalability and Harmonization Agent."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from apps.components.ui_style import st_stretch_kwargs, style_chart
from hf_omop_demo.db import ROOT

SCALABILITY_DIR = ROOT / "outputs" / "runs" / "scalability_benchmark"
HARMONIZATION_DIR = ROOT / "outputs" / "runs" / "harmonization_benchmark"


def _fmt_scale(val: float | int) -> str:
    n = float(val)
    return f"{n / 1e6:g}M" if n >= 1e6 else (f"{n / 1e3:g}K" if n >= 1e3 else f"{int(n)}")


def _fmt_compact(val: float | int) -> str:
    n = float(val)
    return f"{n / 1e6:.1f}M" if n >= 1e6 else (f"{n / 1e3:.1f}K" if n >= 1e3 else f"{n:.0f}")


def _load_csv_files(directory: Path, pattern: str) -> list[Path]:
    return sorted(directory.glob(pattern), key=lambda p: p.name, reverse=True) if directory.is_dir() else []


def _read_csv_safe(path: Path) -> pd.DataFrame | None:
    try:
        df = pd.read_csv(path)
        return None if df.empty else df
    except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
        return None


def _style_fig(fig: go.Figure, *, height: int = 350, margin: dict | None = None, **kwargs: object) -> go.Figure:
    style_chart(
        fig, height=height, margin=margin or dict(l=40, r=20, t=42, b=40),
        bargap=0.26, bargroupgap=0.12, hovermode="x unified", **kwargs,
    )
    fig.update_xaxes(showgrid=False)
    return fig


def _num_cfg(spec: dict[str, tuple[str, str]]) -> dict[str, st.column_config.NumberColumn]:
    return {k: st.column_config.NumberColumn(lbl, format=fmt) for k, (lbl, fmt) in spec.items()}


def _render_scalability_tab() -> None:
    stretch = st_stretch_kwargs()
    files = _load_csv_files(SCALABILITY_DIR, "scalability_*.csv")
    if not files:
        st.info(f"Chưa tìm thấy dữ liệu benchmark tại `{SCALABILITY_DIR.relative_to(ROOT)}`.")
        return
    sel = files[0] if len(files) == 1 else st.selectbox("Chọn lần chạy Scalability", files, format_func=lambda p: p.name, key="bench_scalability_file")
    df = _read_csv_safe(sel)
    if df is None:
        st.info(f"Tệp `{sel.name}` không có dữ liệu hợp lệ.")
        return

    df = df.sort_values("n_rows", ascending=True).reset_index(drop=True)
    df["scale_label"] = df["n_rows"].apply(_fmt_scale)
    top = df.iloc[-1]

    k1, k2, k3, k4, k5 = st.columns(5, gap="small", border=True)
    k1.metric("Quy mô lớn nhất", f"{_fmt_scale(top['n_rows'])} → {_fmt_compact(top['cdm_total_rows'])}", help=f"Bronze: {int(top['n_rows']):,} dòng → CDM: {int(top['cdm_total_rows']):,} dòng")
    k2.metric("Tốc độ COPY", f"{_fmt_compact(top['copy_rows_per_s'])}/s", help=f"Thông lượng nạp Bronze COPY: {float(top['copy_rows_per_s']):,.1f} rows/s")
    k3.metric("Tốc độ Transform", f"{_fmt_compact(top['cdm_out_rows_per_s'])}/s", help=f"Thông lượng đầu ra OMOP CDM: {float(top['cdm_out_rows_per_s']):,.1f} rows/s")
    k4.metric("Peak RAM", f"{float(top['peak_rss_mb']):.1f} MB", help="Bộ nhớ thường trú tối đa (Peak RSS)")
    k5.metric("Hybrid Agent", f"{float(top['agent_hybrid_s']):.2f} s", help="Thời gian xử lý của Hybrid Agent ở quy mô lớn nhất")

    c_left, c_right = st.columns(2, gap="small", border=True)
    with c_left:
        st.markdown("**Thời gian xử lý theo công đoạn**")
        fig_t = go.Figure()
        for col, lbl, clr in (("bronze_copy_s", "Bronze COPY", "#4275db"), ("profile_o1_s", "Profile", "#58abc5"), ("agent_hybrid_s", "Hybrid Agent", "#9266dc"), ("sql_transform_s", "Transform", "#0d9488")):
            if col in df.columns:
                vals = df[col].astype(float)
                fig_t.add_trace(go.Bar(name=lbl, x=df["scale_label"], y=vals.clip(lower=1e-4), marker_color=clr, text=[f"{v:.2f}s" if v < 10 else f"{v:.0f}s" for v in vals], textposition="outside", cliponaxis=False))
        _style_fig(fig_t, barmode="group", yaxis_type="log", margin=dict(l=44, r=16, t=44, b=42))
        fig_t.update_xaxes(title_text="Quy mô đầu vào")
        fig_t.update_yaxes(title_text="Thời gian (s, log)", dtick=1, tickformat="~g")
        st.plotly_chart(fig_t, **stretch)

    with c_right:
        st.markdown("**Thông lượng và bộ nhớ**")
        fig_tp = make_subplots(specs=[[{"secondary_y": True}]])
        for col, lbl, clr in (("copy_rows_per_s", "COPY (rows/s)", "#4275db"), ("cdm_out_rows_per_s", "CDM Out (rows/s)", "#0d9488")):
            if col in df.columns:
                fig_tp.add_trace(go.Bar(name=lbl, x=df["scale_label"], y=df[col], marker_color=clr, opacity=0.85), secondary_y=False)
        if "peak_rss_mb" in df.columns:
            fig_tp.add_trace(go.Scatter(name="Peak RSS (MB)", x=df["scale_label"], y=df["peak_rss_mb"], mode="lines+markers", line=dict(color="#e59123", width=2.5), marker=dict(size=8)), secondary_y=True)
        _style_fig(fig_tp, barmode="group", margin=dict(l=44, r=44, t=44, b=42))
        fig_tp.update_xaxes(title_text="Quy mô đầu vào")
        fig_tp.update_yaxes(title_text="Thông lượng (rows/s)", secondary_y=False)
        fig_tp.update_yaxes(title_text="Peak RSS (MB)", secondary_y=True, showgrid=False, rangemode="tozero", nticks=5)
        st.plotly_chart(fig_tp, **stretch)

    with st.expander("Bảng số liệu Scalability chi tiết", expanded=False):
        st.dataframe(df.drop(columns=["scale_label"]), hide_index=True, column_config=_num_cfg({"n_rows": ("n_rows", "%d"), "cdm_total_rows": ("cdm_total_rows", "%d"), "copy_rows_per_s": ("copy_rows/s", "%.1f"), "transform_rows_per_s": ("transform_rows/s", "%.1f"), "cdm_out_rows_per_s": ("cdm_out_rows/s", "%.1f"), "peak_rss_mb": ("peak_rss_mb", "%.1f"), "slot_accuracy": ("slot_accuracy", "%.4f")}), **stretch)


def _render_harmonization_tab() -> None:
    stretch = st_stretch_kwargs()
    files = _load_csv_files(HARMONIZATION_DIR, "summary_*.csv")
    if not files:
        st.info(f"Chưa tìm thấy dữ liệu benchmark Harmonization Agent tại `{HARMONIZATION_DIR.relative_to(ROOT)}`.")
        return
    c_file, c_mode = st.columns([1.2, 1.8])
    sel = c_file.selectbox("Chọn lần chạy Harmonization", files, format_func=lambda p: p.name, key="bench_harmonization_file")
    df = _read_csv_safe(sel)
    if df is None:
        st.info(f"Tệp `{sel.name}` không có dữ liệu hợp lệ.")
        return

    modes = list(dict.fromkeys(df["mode"].dropna().astype(str)))
    sel_modes = c_mode.multiselect("Lọc theo Mode", options=modes, default=modes, key=f"bench_harmonization_modes_{sel.name}")
    flt = df[df["mode"].astype(str).isin(sel_modes)].copy() if sel_modes else pd.DataFrame()
    if flt.empty:
        st.info("Hãy chọn ít nhất một `mode` có dữ liệu để hiển thị.")
        return

    m1, m2, m3, m4, m5 = st.columns(5, gap="small", border=True)
    m1.metric("Mean Slot Acc", f"{flt['top1_slot_accuracy'].mean():.3f}")
    m2.metric("Mean Macro F1", f"{flt['macro_f1'].mean():.3f}")
    m3.metric("Mean Unit Acc", f"{flt['unit_accuracy'].mean():.3f}")
    m4.metric("Mean ECE", f"{flt['ece'].mean():.4f}")
    m5.metric("Mean Escalation", f"{flt['escalation_rate'].mean() * 100:.1f}%")

    flt["case_mode"] = flt["case"].astype(str) if len(sel_modes) == 1 else flt["case"].astype(str) + " (" + flt["mode"].astype(str) + ")"
    # Keep full case/mode names for hover while shortening crowded axis labels.
    ticks = flt["case_mode"].str.replace(" (decision_only)", " · D", regex=False).str.replace(" (hybrid)", " · H", regex=False)
    if {"decision_only", "hybrid"}.issubset(sel_modes):
        st.caption("D = decision_only · H = hybrid")
    c_left, c_right = st.columns(2, gap="small", border=True)
    with c_left:
        st.markdown("**Độ chính xác Slot, Macro F1 & Unit theo Test Case**")
        fig_a = go.Figure()
        for col, lbl, clr in (("top1_slot_accuracy", "Top-1 Slot", "#4275db"), ("macro_f1", "Macro F1", "#0d9488"), ("unit_accuracy", "Unit Acc", "#58abc5")):
            if col in flt.columns:
                fig_a.add_trace(go.Bar(name=lbl, x=flt["case_mode"], y=flt[col], marker_color=clr))
        _style_fig(fig_a, height=390, barmode="group", margin=dict(l=52, r=24, t=44, b=105))
        fig_a.update_xaxes(tickangle=-50, tickvals=flt["case_mode"], ticktext=ticks, tickfont_size=11)
        fig_a.update_yaxes(title_text="Score", range=[0, 1.08])
        st.plotly_chart(fig_a, **stretch)

    with c_right:
        st.markdown("**ECE, Escalation Rate & Latency (ms)**")
        fig_c = make_subplots(specs=[[{"secondary_y": True}]])
        for col, lbl, clr, op in (("ece", "ECE", "#e59123", 0.88), ("escalation_rate", "Escalation", "#9266dc", 0.85)):
            if col in flt.columns:
                fig_c.add_trace(go.Bar(name=lbl, x=flt["case_mode"], y=flt[col], marker_color=clr, opacity=op), secondary_y=False)
        if "latency_ms" in flt.columns:
            fig_c.add_trace(go.Scatter(name="Latency (ms)", x=flt["case_mode"], y=flt["latency_ms"], mode="lines+markers", line=dict(color="#e35b63", width=2.2), marker=dict(size=7)), secondary_y=True)
        _style_fig(fig_c, height=390, barmode="group", margin=dict(l=52, r=48, t=44, b=105))
        fig_c.update_xaxes(tickangle=-50, tickvals=flt["case_mode"], ticktext=ticks, tickfont_size=11)
        fig_c.update_yaxes(title_text="ECE / Escalation", secondary_y=False, rangemode="tozero")
        fig_c.update_yaxes(title_text="Latency (ms)", secondary_y=True, showgrid=False, rangemode="tozero", nticks=5)
        st.plotly_chart(fig_c, **stretch)

    st.subheader("Bảng so sánh đầy đủ")
    disp_cols = [c for c in flt.columns if c != "case_mode"]
    st.dataframe(flt[disp_cols], hide_index=True, column_config=_num_cfg({"top1_slot_accuracy": ("top1_slot_acc", "%.4f"), "macro_f1": ("macro_f1", "%.4f"), "unit_accuracy": ("unit_acc", "%.4f"), "date_format_accuracy": ("date_acc", "%.4f"), "ece": ("ece", "%.4f"), "escalation_rate": ("escalation_rate", "%.4f"), "latency_ms": ("latency_ms", "%.1f")}), **stretch)


def render_benchmark() -> None:
    """Render the Benchmark evaluation page from read-only output artifacts."""
    st.title("Benchmark")
    st.caption("So sánh hiệu năng và độ chính xác từ các lần chạy đã lưu. Chế độ chỉ đọc.")
    t1, t2 = st.tabs(["Khả năng mở rộng (Scalability)", "Độ chính xác Harmonization Agent"])
    with t1:
        _render_scalability_tab()
    with t2:
        _render_harmonization_tab()
