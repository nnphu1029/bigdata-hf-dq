"""Generate Diagram 04: UML 2.5 Sequence Diagram - Async DQ & Gold Gate (`docs/diagrams/svg/04_seq_dq_gold.svg`)."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from uml_common import (  # noqa: E402
    BLUE,
    BLUE_TINT,
    BORDER,
    GRAY,
    GREEN,
    GREEN_TINT,
    LIGHT_BG,
    NAVY,
    NAVY_TINT,
    ORANGE,
    ORANGE_TINT,
    SUBTEXT,
    TEAL,
    TEAL_TINT,
    WHITE,
    draw_activation,
    draw_fragment,
    draw_lifeline,
    draw_msg,
    draw_text_multiline,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "04_seq_dq_gold.svg"

WIDTH = 1400
HEIGHT = 900

ACT_HALF = 6.0


def _edge(x_from: float, x_to: float, src_active: bool = True, dst_active: bool = True) -> tuple[float, float]:
    """Adjust arrow endpoints so arrowheads land cleanly on activation bar borders."""
    if x_to > x_from:
        return (x_from + (ACT_HALF if src_active else 0.0), x_to - (ACT_HALF if dst_active else 0.0))
    return (x_from - (ACT_HALF if src_active else 0.0), x_to + (ACT_HALF if dst_active else 0.0))


def _draw_legend(y: float) -> str:
    """Render a compact UML 2.5 sequence legend bar at the bottom of the canvas."""
    parts = [
        f'<rect x="20" y="{y}" width="{WIDTH - 40}" height="28" rx="5" '
        f'fill="{LIGHT_BG}" stroke="{BORDER}" stroke-width="1.1"/>',
        draw_text_multiline(34, y + 18, ["Ký hiệu UML 2.5:"], size=10.0, weight="bold", fill=NAVY, anchor="start"),
        # Sync call
        f'<line x1="148" y1="{y + 14}" x2="188" y2="{y + 14}" stroke="{NAVY}" '
        f'stroke-width="1.5" marker-end="url(#arrow-solid)"/>',
        draw_text_multiline(195, y + 18, ["Đồng bộ (Sync)"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Async call
        f'<line x1="302" y1="{y + 14}" x2="342" y2="{y + 14}" stroke="{TEAL}" '
        f'stroke-width="1.5" marker-end="url(#arrow-open)"/>',
        draw_text_multiline(349, y + 18, ["Bất đồng bộ (Async)"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Return dashed
        f'<line x1="482" y1="{y + 14}" x2="522" y2="{y + 14}" stroke="{GRAY}" '
        f'stroke-width="1.5" stroke-dasharray="6,4" marker-end="url(#arrow-open)"/>',
        draw_text_multiline(529, y + 18, ["Trả kết quả"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Combined fragments
        f'<rect x="614" y="{y + 7}" width="24" height="14" rx="2" fill="{TEAL_TINT}" stroke="{TEAL}" stroke-width="1.2"/>',
        draw_text_multiline(645, y + 18, ["Khối kết hợp (par / loop / opt)"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Concurrency note
        draw_text_multiline(
            WIDTH - 34,
            y + 18,
            ["Bảo vệ đồng thời: _JOB_LOCK (tiến trình) + pg_try_advisory_xact_lock(482621) (CSDL)"],
            size=9.7,
            fill=SUBTEXT,
            anchor="end",
            italic=True,
        ),
    ]
    return "\n".join(parts)


def build_diagram() -> str:
    # Evenly spaced 7 lifelines across 1400px canvas (step = 200px)
    xs = [98.0, 298.0, 498.0, 698.0, 898.0, 1098.0, 1298.0]
    x_ui, x_run, x_pipe, x_eng, x_stub, x_pg, x_stew = xs

    top_y = 58.0
    box_w = 166.0
    box_h = 52.0
    bottom_y = 856.0

    lifelines_cfg = [
        (x_ui, ["Dashboard UI"], "UI", BLUE_TINT, BLUE),
        (x_run, ["Async Runner", "(ui_backend)"], "service", TEAL_TINT, TEAL),
        (x_pipe, ["DQ Pipeline", "(Phase 0-5)"], "pipeline", NAVY_TINT, NAVY),
        (x_eng, ["Rules & ML Engine", "(SQL + IF/IQR/PSI)"], "engine", ORANGE_TINT, ORANGE),
        (x_stub, ["Proposal Stub", "(cdm_stub)"], "service", LIGHT_BG, BLUE),
        (x_pg, ["PostgreSQL", "(analytics / gold)"], "database", GREEN_TINT, GREEN),
        (x_stew, ["Data Steward"], "actor", NAVY_TINT, NAVY),
    ]

    parts: list[str] = []

    # ------------------------------------------------------------------
    # Layer 1: Lifelines
    # ------------------------------------------------------------------
    for cx, labels, stereo, fill, stroke in lifelines_cfg:
        parts.append(
            draw_lifeline(
                cx,
                top_y,
                bottom_y,
                label_lines=labels,
                stereotype=stereo,
                fill=fill,
                stroke=stroke,
                box_w=box_w,
                box_h=box_h,
            )
        )

    # ------------------------------------------------------------------
    # Layer 2: Execution Specifications (Activation Bars)
    # ------------------------------------------------------------------
    activations = [
        # Dashboard UI: launch async job, poll live logs, handle drawers & Gold gate
        (x_ui, 138, 198, "#E0F2FE", BLUE),
        (x_ui, 550, 596, "#E0F2FE", BLUE),
        (x_ui, 632, 842, "#E0F2FE", BLUE),
        # Async Runner: acquire _JOB_LOCK, log start, spawn daemon thread
        (x_run, 140, 258, TEAL_TINT, TEAL),
        # Proposal Stub: run_demo_check + advisory lock + create_proposals + review_proposal
        (x_stub, 244, 480, "#E0F2FE", BLUE),
        (x_stub, 684, 730, "#E0F2FE", BLUE),
        # DQ Pipeline: Phase 0-5 execution
        (x_pipe, 310, 442, NAVY_TINT, NAVY),
        # Rules & ML Engine: SQL rules + IQR/PSI/IF
        (x_eng, 370, 384, ORANGE_TINT, ORANGE),
        # PostgreSQL: event_log, advisory lock, rule_override, persist, poll, drawers, Gold
        (x_pg, 166, 180, GREEN_TINT, GREEN),
        (x_pg, 282, 298, GREEN_TINT, GREEN),
        (x_pg, 336, 350, GREEN_TINT, GREEN),
        (x_pg, 404, 480, GREEN_TINT, GREEN),
        (x_pg, 552, 568, GREEN_TINT, GREEN),
        (x_pg, 656, 670, GREEN_TINT, GREEN),
        (x_pg, 718, 732, GREEN_TINT, GREEN),
        (x_pg, 746, 760, GREEN_TINT, GREEN),
        (x_pg, 800, 840, GREEN_TINT, GREEN),
        # Data Steward interacting with drawers
        (x_stew, 630, 646, NAVY_TINT, NAVY),
    ]
    for cx, y1, y2, fill, stroke in activations:
        parts.append(draw_activation(cx, y1, y2, w=12, fill=fill, stroke=stroke))

    # ------------------------------------------------------------------
    # Layer 3: Combined Fragments (`par`, nested `loop`, and `opt`)
    # ------------------------------------------------------------------
    # Fragment 1: par (Background DQ Execution || Live Log Polling every 3s)
    parts.append(
        draw_fragment(
            x=28,
            y=208,
            w=1142,
            h=404,
            operator="par",
            guard="Background DQ Execution",
            alt_divider_y=488,
            alt_guard2="Live Log Polling (every 3s)",
            stroke=TEAL,
            fill="none",
        )
    )

    # Nested Fragment 2: loop [job_status == running] inside bottom region of par
    parts.append(
        draw_fragment(
            x=44,
            y=516,
            w=1110,
            h=86,
            operator="loop",
            guard="job_status == running",
            stroke=BLUE,
            fill="none",
        )
    )

    # Fragment 3: opt [eligible_pct >= threshold AND NOT published]
    parts.append(
        draw_fragment(
            x=28,
            y=764,
            w=1142,
            h=84,
            operator="opt",
            guard="eligible_pct >= threshold AND NOT published",
            stroke=GREEN,
            fill="none",
        )
    )

    # ------------------------------------------------------------------
    # Layer 4: Numbered UML 2.5 Messages
    # ------------------------------------------------------------------
    # Start async DQ job
    x1, x2 = _edge(x_ui, x_run)
    parts.append(
        draw_msg(
            x1,
            x2,
            148,
            ["1: start_dq_check_async()", "(_JOB_LOCK + daemon thread)"],
            label_offset=-15,
            stroke=NAVY,
        )
    )

    x1, x2 = _edge(x_run, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            172,
            "2: log_event(\"Bắt đầu kiểm tra DQ\") -> INSERT analytics.event_log",
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_run, x_ui)
    parts.append(draw_msg(x1, x2, 194, "3: True (đã mở luồng nền)", dashed=True, stroke=GRAY))

    # --- par Top Region: [Background DQ Execution] ---
    x1, x2 = _edge(x_run, x_stub)
    parts.append(
        draw_msg(
            x1,
            x2,
            250,
            "4: run_demo_check(engine, run_pipeline)",
            async_open=True,
            stroke=TEAL,
        )
    )

    x1, x2 = _edge(x_stub, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            288,
            ["5: pg_try_advisory_xact_lock", "(482621) + khóa đọc cdm.*"],
            label_offset=-15,
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_stub, x_pipe)
    parts.append(draw_msg(x1, x2, 314, "6: run_pipeline() [Phase 0-5]", stroke=NAVY))

    x1, x2 = _edge(x_pipe, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            340,
            "7: Đọc analytics.rule_override hợp nhất với rule_catalog.csv",
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_pipe, x_eng)
    parts.append(
        draw_msg(
            x1,
            x2,
            378,
            ["8: Luật SQL (CUSTOM_SQL)", "+ IQR / PSI / Isolation Forest"],
            label_offset=-15,
            stroke=ORANGE,
        )
    )

    x1, x2 = _edge(x_pipe, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            410,
            "9: Lưu dq_run, issue_detail, issue_group, rule_run_summary, quality_metric",
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_pipe, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            436,
            "10: Ghi tiến độ từng pha -> analytics.event_log",
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_stub, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            474,
            ["11: create_proposals()", "-> INSERT cdm_proposal"],
            label_offset=-15,
            stroke=GREEN,
        )
    )

    # --- par Bottom Region: [Live Log Polling (every 3s)] ---
    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            560,
            "12: SELECT analytics.event_log LIMIT 200 (chỉ đọc, không chạy lại pipeline)",
            stroke=BLUE,
        )
    )

    parts.append(
        draw_msg(
            x_ui + ACT_HALF,
            x_ui + ACT_HALF,
            572,
            "13: Khi hoàn tất -> st.rerun(scope=\"app\") cập nhật Stepper, KPI & biểu đồ",
            self_loop=True,
            stroke=BLUE,
            loop_w=34,
            loop_h=20,
        )
    )

    # --- Steward Interaction (Rules Drawer & Review Drawer) ---
    x1, x2 = _edge(x_stew, x_ui)
    parts.append(
        draw_msg(
            x1,
            x2,
            636,
            "14: Bật/tắt luật trong ngăn Luật hoặc duyệt đề xuất trong ngăn Duyệt",
            stroke=NAVY,
        )
    )

    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            662,
            "15: set_rule_enabled() -> UPSERT analytics.rule_override + log_event()",
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_ui, x_stub)
    parts.append(
        draw_msg(
            x1,
            x2,
            688,
            "16: review_proposal(run_id, group_id, decision)",
            stroke=BLUE,
        )
    )

    x1, x2 = _edge(x_stub, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            724,
            ["17: UPDATE cdm_proposal", "+ log_event()"],
            label_offset=-15,
            stroke=GREEN,
        )
    )

    # --- Gold Gate Assessment & opt Publish ---
    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            752,
            "18: assess(threshold) -> đánh giá eligible_pct & trạng thái published",
            stroke=GREEN,
        )
    )

    # Inside opt [eligible_pct >= threshold AND NOT published]
    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            808,
            "19: publish(run_id, threshold) [REPEATABLE READ / lock] -> INSERT gold.omop_release & gold.omop_*",
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            834,
            "20: log_event(\"Đã phát hành Gold snapshot\") & cập nhật lịch sử phát hành",
            stroke=GREEN,
        )
    )

    # ------------------------------------------------------------------
    # Layer 5: Legend Bar
    # ------------------------------------------------------------------
    parts.append(_draw_legend(864))

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Sequence Diagram 04 - Kiểm tra DQ nền, Giám sát động & Cổng Gold",
        subtitle="UML 2.5 · Async Thread, Live Polling & Gold Gate",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    svg = build_diagram()
    OUT_SVG.write_text(svg, encoding="utf-8")
    print(f"Generated {OUT_SVG} ({len(svg):,} bytes)")


if __name__ == "__main__":
    main()
