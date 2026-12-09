"""Generate Diagram 03: UML 2.5 Sequence Diagram - Harmonization HITL (`docs/diagrams/svg/03_seq_harmonization.svg`)."""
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
    RED,
    RED_TINT,
    SUBTEXT,
    TEAL,
    TEAL_TINT,
    WHITE,
    draw_activation,
    draw_fragment,
    draw_lifeline,
    draw_msg,
    draw_pill_label,
    draw_text_multiline,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "03_seq_harmonization.svg"

WIDTH = 1400
HEIGHT = 900

# Activation bar half-width (draw_activation uses w=12 by default)
ACT_HALF = 6.0


def _edge(x_from: float, x_to: float, src_active: bool = True, dst_active: bool = True) -> tuple[float, float]:
    """Adjust arrow endpoints so arrowheads meet activation bar borders cleanly."""
    if x_to > x_from:
        return (x_from + (ACT_HALF if src_active else 0.0), x_to - (ACT_HALF if dst_active else 0.0))
    return (x_from - (ACT_HALF if src_active else 0.0), x_to + (ACT_HALF if dst_active else 0.0))


def _draw_legend(y: float) -> str:
    """Render a compact UML 2.5 sequence legend bar at the bottom of the canvas."""
    parts = [
        f'<rect x="20" y="{y}" width="{WIDTH - 40}" height="28" rx="5" '
        f'fill="{LIGHT_BG}" stroke="{BORDER}" stroke-width="1.1"/>',
        draw_text_multiline(34, y + 18, ["Ký hiệu UML 2.5:"], size=10.0, weight="bold", fill=NAVY, anchor="start"),
        # Sync message
        f'<line x1="148" y1="{y + 14}" x2="188" y2="{y + 14}" stroke="{NAVY}" '
        f'stroke-width="1.5" marker-end="url(#arrow-solid)"/>',
        draw_text_multiline(195, y + 18, ["Gọi đồng bộ"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Return message
        f'<line x1="286" y1="{y + 14}" x2="326" y2="{y + 14}" stroke="{GRAY}" '
        f'stroke-width="1.5" stroke-dasharray="6,4" marker-end="url(#arrow-open)"/>',
        draw_text_multiline(333, y + 18, ["Trả kết quả"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Activation bar
        f'<rect x="424" y="{y + 7}" width="10" height="14" rx="1.5" fill="#E0F2FE" stroke="{BLUE}" stroke-width="1.2"/>',
        draw_text_multiline(441, y + 18, ["Thanh thực thi"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Combined fragment
        f'<rect x="546" y="{y + 7}" width="24" height="14" rx="2" fill="{TEAL_TINT}" stroke="{TEAL}" stroke-width="1.2"/>',
        draw_text_multiline(577, y + 18, ["Khối điều kiện (alt / loop)"], size=9.8, fill=SUBTEXT, anchor="start"),
        # Escalation note
        draw_text_multiline(
            WIDTH - 34,
            y + 18,
            ["Ngưỡng chuyển tầng: conf < 0.80 hoặc margin < 0.20 (chỉ gửi cột không chắc chắn lên LLM)"],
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
    x_stew, x_ui, x_load, x_pg, x_orch, x_sys1, x_sys2 = xs

    top_y = 58.0
    box_w = 166.0
    box_h = 52.0
    bottom_y = 852.0

    lifelines_cfg = [
        (x_stew, ["Data Steward"], "actor", NAVY_TINT, NAVY),
        (x_ui, ["Ingest Wizard"], "UI", BLUE_TINT, BLUE),
        (x_load, ["SourceLoader", "& Profiler"], "service", TEAL_TINT, TEAL),
        (x_pg, ["PostgreSQL", "bronze.* / cdm.*"], "database", GREEN_TINT, GREEN),
        (x_orch, ["Harmonizer", "Orchestrator"], "agent", ORANGE_TINT, ORANGE),
        (x_sys1, ["System-1", "Liquid API"], "external", LIGHT_BG, BLUE),
        (x_sys2, ["System-2", "Gemini LLM"], "external", RED_TINT, RED),
    ]

    parts: list[str] = []

    # ------------------------------------------------------------------
    # Layer 1: Lifelines (stems + top headers)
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
        # Data Steward active during upload/ingest, HITL review loop, and final confirm
        (x_stew, 132, 148, NAVY_TINT, NAVY),
        (x_stew, 650, 704, NAVY_TINT, NAVY),
        (x_stew, 730, 746, NAVY_TINT, NAVY),
        # Ingest Wizard orchestrating Steps 1-4
        (x_ui, 134, 608, "#E0F2FE", BLUE),
        (x_ui, 652, 706, "#E0F2FE", BLUE),
        (x_ui, 732, 842, "#E0F2FE", BLUE),
        # SourceLoader & Profiler (Bronze load + O(1) profiling)
        (x_load, 168, 294, TEAL_TINT, TEAL),
        # PostgreSQL (COPY, SELECT stats, dry-run ROLLBACK, INSERT cdm.*)
        (x_pg, 198, 214, GREEN_TINT, GREEN),
        (x_pg, 256, 272, GREEN_TINT, GREEN),
        (x_pg, 690, 706, GREEN_TINT, GREEN),
        (x_pg, 766, 808, GREEN_TINT, GREEN),
        # HarmonizerOrchestrator (System-1, alt System-2, ConstraintSolver)
        (x_orch, 318, 606, ORANGE_TINT, ORANGE),
        # System-1 Liquid API
        (x_sys1, 346, 392, "#E0F2FE", BLUE),
        # System-2 Gemini LLM (only inside alt uncertain branch)
        (x_sys2, 444, 480, RED_TINT, RED),
    ]
    for cx, y1, y2, fill, stroke in activations:
        parts.append(draw_activation(cx, y1, y2, w=12, fill=fill, stroke=stroke))

    # ------------------------------------------------------------------
    # Layer 3: Combined Fragments (`alt` & `loop`)
    # ------------------------------------------------------------------
    # Fragment 1: alt [conf < 0.80 OR margin < 0.20] / [else]
    parts.append(
        draw_fragment(
            x=834,
            y=402,
            w=534,
            h=138,
            operator="alt",
            guard="conf < 0.80 OR margin < 0.20",
            alt_divider_y=492,
            alt_guard2="else",
            stroke=TEAL,
            fill="none",
        )
    )
    # Concise [else] behavior pill cleanly clear of [else] guard and lifelines
    parts.append(
        draw_pill_label(
            cx=1138,
            cy=517,
            label=["Giữ trực tiếp quyết định System-1 (không gọi LLM)"],
            size=10.2,
            fill=TEAL,
            bg=TEAL_TINT,
            border=TEAL,
            weight="600",
            pad_x=8,
            pad_y=3.5,
        )
    )

    # Fragment 2: loop [HITL chỉnh sửa ánh xạ]
    parts.append(
        draw_fragment(
            x=38,
            y=616,
            w=726,
            h=98,
            operator="loop",
            guard="HITL chỉnh sửa ánh xạ",
            stroke=BLUE,
            fill="none",
        )
    )

    # ------------------------------------------------------------------
    # Layer 4: Numbered UML 2.5 Messages
    # ------------------------------------------------------------------
    # Step 1-2: Source ingestion -> Bronze COPY -> O(1) Profile
    x1, x2 = _edge(x_stew, x_ui)
    parts.append(draw_msg(x1, x2, 138, "1: Tải CSV/JSONL / Preset", stroke=NAVY))

    x1, x2 = _edge(x_ui, x_load)
    parts.append(
        draw_msg(
            x1,
            x2,
            178,
            ["2: Nạp nguồn phẳng", "load_single_source_dataframe()"],
            label_offset=-15,
            stroke=NAVY,
        )
    )

    x1, x2 = _edge(x_load, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            210,
            ["3: COPY bronze.raw_source", "+ analytics.source_upload"],
            label_offset=-15,
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_ui, x_load)
    parts.append(draw_msg(x1, x2, 238, "4: profile_bronze_table()", stroke=NAVY))

    x1, x2 = _edge(x_load, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            268,
            ["5: SELECT thống kê O(1)", "(mẫu <= 1.000 dòng)"],
            label_offset=-15,
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_load, x_ui)
    parts.append(draw_msg(x1, x2, 292, "6: TableProfile", dashed=True, stroke=GRAY))

    # Step 3: Hybrid 2-tier harmonization (System-1 -> alt System-2 -> ConstraintSolver)
    x1, x2 = _edge(x_ui, x_orch)
    parts.append(draw_msg(x1, x2, 322, "7: propose_mapping(profile, mode=\"hybrid\")", stroke=ORANGE))

    x1, x2 = _edge(x_orch, x_sys1)
    parts.append(draw_msg(x1, x2, 350, "8: predict_batch(questions)", stroke=BLUE))

    x1, x2 = _edge(x_sys1, x_orch)
    parts.append(
        draw_msg(
            x1,
            x2,
            390,
            ["9: xác suất hiệu chuẩn,", "confidence & margin"],
            dashed=True,
            label_offset=-15,
            stroke=GRAY,
        )
    )

    # Inside alt [conf < 0.80 OR margin < 0.20]
    x1, x2 = _edge(x_orch, x_sys2)
    parts.append(
        draw_msg(
            x1,
            x2,
            448,
            "10: generate(chỉ các cột không chắc chắn)",
            stroke=RED,
        )
    )

    x1, x2 = _edge(x_sys2, x_orch)
    parts.append(
        draw_msg(
            x1,
            x2,
            476,
            "11: trả đề xuất tinh chỉnh (refined candidates)",
            dashed=True,
            stroke=GRAY,
        )
    )

    # Self-call on HarmonizerOrchestrator: ConstraintSolver.solve()
    parts.append(
        draw_msg(
            x_orch + ACT_HALF,
            x_orch + ACT_HALF,
            552,
            ["12: ConstraintSolver.solve()", "(slot duy nhất, kiểm tra cặp BP)"],
            self_loop=True,
            stroke=ORANGE,
            loop_w=34,
            loop_h=24,
        )
    )

    # Return MappingSpec to Ingest Wizard
    x1, x2 = _edge(x_orch, x_ui)
    parts.append(
        draw_msg(
            x1,
            x2,
            602,
            "13: MappingSpec (hiển thị bảng chỉnh sửa & độ chính xác Ground Truth)",
            dashed=True,
            stroke=GRAY,
        )
    )

    # Inside loop [HITL chỉnh sửa ánh xạ]
    x1, x2 = _edge(x_stew, x_ui)
    parts.append(
        draw_msg(
            x1,
            x2,
            668,
            ["14: Chỉnh ánh xạ &", "gọi dry_run_preview()"],
            label_offset=-15,
            stroke=NAVY,
        )
    )

    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            698,
            "15: BEGIN; chạy thử trên 200 dòng (temp); ROLLBACK",
            stroke=GREEN,
        )
    )

    # Step 4: Confirm & Load into 4 cdm.* tables + harmonization_run + log_event
    x1, x2 = _edge(x_stew, x_ui)
    parts.append(draw_msg(x1, x2, 738, "16: Xác nhận & Nạp CDM", stroke=NAVY))

    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            776,
            [
                "17: normalize_from_mapping()",
                "-> SQLCompiler.compile_and_execute()",
            ],
            label_offset=-15,
            stroke=GREEN,
        )
    )

    x1, x2 = _edge(x_ui, x_pg)
    parts.append(
        draw_msg(
            x1,
            x2,
            804,
            "18: INSERT 4 bảng cdm.*, harmonization_run & log_event()",
            stroke=GREEN,
        )
    )

    # Switch page to Dashboard & trigger Async DQ
    parts.append(
        draw_msg(
            x_ui + ACT_HALF,
            x_ui + ACT_HALF,
            818,
            "19: Chuyển trang Dashboard & đặt TRIGGER_DQ_KEY -> kích hoạt kiểm tra DQ nền",
            self_loop=True,
            stroke=BLUE,
            loop_w=34,
            loop_h=20,
        )
    )

    # ------------------------------------------------------------------
    # Layer 5: Legend Bar
    # ------------------------------------------------------------------
    parts.append(_draw_legend(862))

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Sequence Diagram 03 - Nạp nguồn & Hài hòa lai 2 tầng (HITL)",
        subtitle="UML 2.5 · Bronze -> OMOP CDM 5.4",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    svg = build_diagram()
    OUT_SVG.write_text(svg, encoding="utf-8")
    print(f"Generated {OUT_SVG} ({len(svg):,} bytes)")


if __name__ == "__main__":
    main()
