"""Generate Diagram 02: UML 2.5 Activity Swimlane Workflow (`docs/diagrams/svg/02_activity_workflow.svg`)."""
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
    ORANGE,
    ORANGE_TINT,
    RED,
    TEAL,
    TEAL_TINT,
    WHITE,
    draw_box,
    draw_diamond,
    draw_final_node,
    draw_fork_bar,
    draw_initial_node,
    draw_polyline_arrow,
    draw_swimlane,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "02_activity_workflow.svg"

WIDTH = 1340
HEIGHT = 860


def build_diagram() -> str:
    parts: list[str] = []

    # ------------------------------------------------------------------
    # 1. Four Vertical UML 2.5 Swimlanes
    # ------------------------------------------------------------------
    lane_y = 56
    lane_h = 786
    hdr_h = 40

    lanes = [
        (18, 286, ["Data Engineer / Steward"], NAVY, LIGHT_BG),
        (304, 336, ["Streamlit UI (3 Trang & Ngăn kéo)"], BLUE, WHITE),
        (640, 374, ["Harmonization & DQ Engine"], TEAL, LIGHT_BG),
        (1014, 308, ["PostgreSQL (Medallion) & Gold"], GREEN, WHITE),
    ]
    for lx, lw, ltitle, h_fill, bg_fill in lanes:
        parts.append(
            draw_swimlane(
                lx,
                lane_y,
                lw,
                lane_h,
                title=ltitle,
                header_fill=h_fill,
                fill=bg_fill,
                stroke=BORDER,
                header_h=hdr_h,
            )
        )

    # ------------------------------------------------------------------
    # 2. Band 1: Initial Node -> Choose Source [Upload vs Preset] -> Bronze & O(1) Profile
    # ------------------------------------------------------------------
    parts.append(draw_initial_node(161, 118, r=9.5, fill=NAVY))
    parts.append(draw_polyline_arrow([(161, 128), (161, 150)], stroke=NAVY))

    parts.append(
        draw_box(
            38,
            150,
            246,
            48,
            title="Chọn nguồn dữ liệu phẳng",
            subtitle_lines=["Tệp thực tế hoặc Preset giả lập"],
            fill=WHITE,
            stroke=NAVY,
            rx=12,
            title_size=11.6,
            subtitle_size=10.0,
        )
    )
    parts.append(draw_polyline_arrow([(284, 174), (319, 174)], stroke=NAVY))

    # Decision: Upload vs Preset
    parts.append(draw_diamond(355, 174, 36, 21, ["Nguồn?"], fill=ORANGE_TINT, stroke=ORANGE, size=10.2))

    # Upload branch (top)
    parts.append(
        draw_polyline_arrow(
            [(355, 153), (355, 134), (426, 134)],
            stroke=BLUE,
            label="[Upload]",
            label_pos=(387, 134),
            label_size=9.6,
            label_weight="bold",
        )
    )
    parts.append(
        draw_box(
            426,
            112,
            194,
            44,
            title="Tải bảng phẳng bệnh viện",
            subtitle_lines=["Đọc tệp CSV / JSONL"],
            fill=BLUE_TINT,
            stroke=BLUE,
            rx=11,
            title_size=11.0,
            subtitle_size=9.7,
        )
    )

    # Preset branch (bottom)
    parts.append(
        draw_polyline_arrow(
            [(355, 195), (355, 212), (426, 212)],
            stroke=BLUE,
            label="[Preset]",
            label_pos=(387, 212),
            label_size=9.6,
            label_weight="bold",
        )
    )
    parts.append(
        draw_box(
            426,
            190,
            194,
            44,
            title="Sinh nguồn giả lập",
            subtitle_lines=["6 kịch bản & tiêm lỗi GT"],
            fill=BLUE_TINT,
            stroke=BLUE,
            rx=11,
            title_size=11.0,
            subtitle_size=9.7,
        )
    )

    # Both branches flow into O(1) Profiler & Bronze Loader
    parts.append(draw_polyline_arrow([(620, 134), (650, 134), (650, 165), (666, 165)], stroke=TEAL))
    parts.append(draw_polyline_arrow([(620, 212), (650, 212), (650, 183), (666, 183)], stroke=TEAL))

    parts.append(
        draw_box(
            666,
            150,
            322,
            48,
            title="Điều phối Nạp & Lập hồ sơ O(1)",
            subtitle_lines=["Lấy mẫu K = 1.000 dòng + Gợi ý cặp cột"],
            fill=TEAL_TINT,
            stroke=TEAL,
            rx=12,
            title_size=11.5,
            subtitle_size=9.9,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(988, 174), (1034, 174)],
            marker_start="arrow-solid",
            marker_end="arrow-solid",
            stroke=GREEN,
        )
    )
    parts.append(
        draw_box(
            1034,
            150,
            268,
            48,
            title="Lưu & Đọc bronze.raw_source",
            subtitle_lines=["PostgreSQL COPY + source_upload"],
            fill=GREEN_TINT,
            stroke=GREEN,
            rx=12,
            title_size=11.4,
            subtitle_size=9.9,
        )
    )

    # ------------------------------------------------------------------
    # 3. Band 2: Hybrid Harmonization (System-1 + ConstraintSolver vs Gemini LLM)
    # ------------------------------------------------------------------
    parts.append(draw_polyline_arrow([(827, 198), (827, 242)], stroke=TEAL))
    parts.append(
        draw_box(
            666,
            242,
            322,
            50,
            title="Chấm điểm System-1 & ConstraintSolver",
            subtitle_lines=["Hungarian (-log p) + Kiểm tra ràng buộc cặp cột"],
            fill=BLUE_TINT,
            stroke=BLUE,
            rx=12,
            title_size=11.5,
            subtitle_size=9.8,
        )
    )
    parts.append(draw_polyline_arrow([(732, 292), (732, 314)], stroke=BLUE))

    # Uncertainty Gate Decision Diamond
    parts.append(
        draw_diamond(
            732,
            344,
            78,
            30,
            ["p >= 0.80 &", "biên >= 0.20?"],
            fill=ORANGE_TINT,
            stroke=ORANGE,
            size=9.7,
        )
    )

    # Escalate branch -> Gemini LLM System-2
    parts.append(
        draw_polyline_arrow(
            [(810, 344), (834, 344)],
            stroke=ORANGE,
            label="[Mơ hồ]",
            label_pos=(816, 310),
            label_fill=ORANGE,
            label_size=9.3,
            label_weight="bold",
        )
    )
    parts.append(
        draw_box(
            834,
            318,
            168,
            52,
            title="Escalate Gemini LLM",
            subtitle_lines=["System-2 + Hậu kiểm khe"],
            fill=ORANGE_TINT,
            stroke=ORANGE,
            rx=11,
            title_size=10.8,
            subtitle_size=9.4,
        )
    )

    # Merge diamond reconverging System-1 direct & System-2 fallback
    parts.append(draw_diamond(732, 408, 11, 11, "", fill=WHITE, stroke=TEAL, shadow=False))
    parts.append(
        draw_polyline_arrow(
            [(732, 374), (732, 397)],
            stroke=TEAL,
            label="[Đạt chuẩn]",
            label_pos=(684, 385),
            label_fill=TEAL,
            label_size=9.4,
            label_weight="bold",
        )
    )
    parts.append(draw_polyline_arrow([(918, 370), (918, 408), (743, 408)], stroke=ORANGE))
    parts.append(draw_polyline_arrow([(721, 408), (618, 408)], stroke=BLUE))

    # ------------------------------------------------------------------
    # 4. Band 3: HITL Review & Edit Mapping [Hợp lệ?] -> Dry-run & Load 4 cdm.*
    # ------------------------------------------------------------------
    parts.append(
        draw_box(
            326,
            384,
            292,
            48,
            title="Duyệt & Chỉnh sửa Mapping (HITL)",
            subtitle_lines=["Bảng ánh xạ, đơn vị, ngày & đối chiếu GT"],
            fill=WHITE,
            stroke=BLUE,
            rx=12,
            title_size=11.5,
            subtitle_size=9.8,
        )
    )
    parts.append(
        draw_box(
            38,
            384,
            246,
            48,
            title="Rà soát & Phê duyệt Ánh xạ",
            subtitle_lines=["Hiệu chỉnh khe OMOP nếu cần"],
            fill=WHITE,
            stroke=NAVY,
            rx=12,
            title_size=11.5,
            subtitle_size=9.9,
        )
    )
    parts.append(draw_polyline_arrow([(284, 408), (326, 408)], stroke=NAVY))
    parts.append(draw_polyline_arrow([(472, 432), (472, 449)], stroke=BLUE))

    # Validation Decision Diamond
    parts.append(draw_diamond(472, 470, 52, 21, ["Hợp lệ?"], fill=ORANGE_TINT, stroke=ORANGE, size=10.3))

    # Invalid loop back to Steward Review
    parts.append(
        draw_polyline_arrow(
            [(420, 470), (161, 470), (161, 432)],
            stroke=RED,
            label="[Chưa hợp lệ]",
            label_pos=(304, 470),
            label_fill=RED,
            label_border=BORDER,
            label_size=9.6,
            label_weight="bold",
        )
    )

    # Valid -> Dry-run & Safe SQL Compiler -> Load 4 cdm.*
    parts.append(
        draw_polyline_arrow(
            [(524, 470), (666, 470)],
            stroke=TEAL,
            label="[Hợp lệ]",
            label_pos=(595, 470),
            label_fill=TEAL,
            label_border=BORDER,
            label_size=9.6,
            label_weight="bold",
        )
    )
    parts.append(
        draw_box(
            666,
            446,
            322,
            48,
            title="Dry-run (pg_temp) & Biên dịch SQL",
            subtitle_lines=["200 dòng thử cô lập -> Bảo toàn tín hiệu lỗi"],
            fill=TEAL_TINT,
            stroke=TEAL,
            rx=12,
            title_size=11.5,
            subtitle_size=9.8,
        )
    )
    parts.append(draw_polyline_arrow([(988, 470), (1034, 470)], stroke=GREEN))
    parts.append(
        draw_box(
            1034,
            444,
            268,
            52,
            title="Nạp 4 bảng chuẩn cdm.*",
            subtitle_lines=["person, condition, measurement, drug"],
            fill=GREEN_TINT,
            stroke=GREEN,
            rx=12,
            title_size=11.4,
            subtitle_size=9.8,
        )
    )

    # ------------------------------------------------------------------
    # 5. Band 4: Fork Bar -> Parallel [Dashboard live 3s] || [Async DQ Pipeline] -> Join Bar
    # ------------------------------------------------------------------
    parts.append(draw_polyline_arrow([(1168, 496), (1168, 513), (827, 513), (827, 528)], stroke=NAVY))
    parts.append(draw_fork_bar(430, 528, 560, h=6, fill=NAVY))

    # Concurrent Thread 1: Streamlit Dashboard 3s Live Polling
    parts.append(draw_polyline_arrow([(472, 534), (472, 558)], stroke=BLUE))
    parts.append(
        draw_box(
            326,
            558,
            292,
            64,
            title="Dashboard & Nhật ký động (Live 3s)",
            subtitle_lines=[
                "Truy vấn SELECT analytics.event_log mỗi 3s",
                "Cập nhật Stepper 6 bước & 5 thẻ KPI",
            ],
            fill=BLUE_TINT,
            stroke=BLUE,
            rx=12,
            title_size=11.4,
            subtitle_size=9.7,
        )
    )
    parts.append(draw_polyline_arrow([(472, 622), (472, 650)], stroke=BLUE))

    # Concurrent Thread 2: Background Async DQ Pipeline + DB Analytics Persistence
    parts.append(draw_polyline_arrow([(827, 534), (827, 556)], stroke=TEAL))
    parts.append(
        draw_box(
            666,
            556,
            322,
            68,
            title="Luồng Kiểm định DQ nền (Async)",
            subtitle_lines=[
                "Hợp nhất rule_override + 33 Luật SQL + Đơn vị",
                "Chạy IQR / PSI / Isolation Forest & Sinh đề xuất",
            ],
            fill=TEAL_TINT,
            stroke=TEAL,
            rx=12,
            title_size=11.4,
            subtitle_size=9.7,
        )
    )
    parts.append(draw_polyline_arrow([(988, 590), (1034, 590)], stroke=GREEN))
    parts.append(
        draw_box(
            1034,
            558,
            268,
            64,
            title="Lưu kết quả & Nhật ký analytics.*",
            subtitle_lines=[
                "dq_run, issue_detail, cdm_proposal,",
                "rule_run_summary & INSERT event_log",
            ],
            fill=WHITE,
            stroke=GREEN,
            rx=12,
            title_size=11.3,
            subtitle_size=9.6,
        )
    )
    parts.append(draw_polyline_arrow([(827, 624), (827, 650)], stroke=TEAL))
    parts.append(draw_polyline_arrow([(1168, 622), (1168, 638), (950, 638), (950, 650)], stroke=GREEN))

    # Join Bar
    parts.append(draw_fork_bar(430, 650, 560, h=6, fill=NAVY))

    # ------------------------------------------------------------------
    # 6. Band 5: Gold Gate Decision -> Review/Toggle Loop OR Publish Gold -> Final Node
    # ------------------------------------------------------------------
    parts.append(draw_polyline_arrow([(472, 656), (472, 682)], stroke=NAVY))
    parts.append(
        draw_diamond(
            472,
            712,
            96,
            30,
            ["Đạt ngưỡng Gold &", "Hết chờ duyệt?"],
            fill=ORANGE_TINT,
            stroke=ORANGE,
            size=10.1,
        )
    )

    # Loop Branch: Review Proposals & Toggle 33 SQL Rules -> Re-run DQ via Fork Bar
    parts.append(
        draw_polyline_arrow(
            [(376, 712), (284, 712)],
            stroke=ORANGE,
            label="[Chưa đạt]",
            label_pos=(330, 712),
            label_fill=ORANGE,
            label_border=BORDER,
            label_size=9.4,
            label_weight="bold",
        )
    )
    parts.append(
        draw_box(
            38,
            684,
            246,
            56,
            title="Duyệt đề xuất & Bật/tắt 33 Luật",
            subtitle_lines=[
                "Ngăn kéo Duyệt (Approve / Reject)",
                "& Cấu hình rule_override",
            ],
            fill=ORANGE_TINT,
            stroke=ORANGE,
            rx=12,
            title_size=11.2,
            subtitle_size=9.6,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(161, 684), (161, 531), (430, 531)],
            stroke=ORANGE,
            label=["Cập nhật đề xuất / rule_override", "-> Kích hoạt kiểm tra lại"],
            label_pos=(161, 608),
            label_fill=ORANGE,
            label_border=BORDER,
            label_size=9.5,
            label_weight="bold",
        )
    )

    # Pass Branch: Publish Gold Snapshot -> Activity Final Node
    parts.append(
        draw_polyline_arrow(
            [(472, 742), (472, 786), (666, 786)],
            stroke=GREEN,
            label="[Đạt Gold & Đã duyệt]",
            label_pos=(569, 786),
            label_fill=GREEN,
            label_border=BORDER,
            label_size=9.6,
            label_weight="bold",
        )
    )
    parts.append(
        draw_box(
            666,
            760,
            322,
            52,
            title="Phát hành Cổng Gold (publish_gold)",
            subtitle_lines=["Khóa SHARE cdm.* & lọc người bệnh sạch (!= INFO)"],
            fill=GREEN_TINT,
            stroke=GREEN,
            rx=12,
            title_size=11.4,
            subtitle_size=9.8,
        )
    )
    parts.append(draw_polyline_arrow([(988, 786), (1028, 786)], stroke=GREEN))
    parts.append(
        draw_box(
            1028,
            760,
            224,
            52,
            title="Lưu Gold Snapshot",
            subtitle_lines=["gold.omop_release & gold.omop_*"],
            fill=GREEN_TINT,
            stroke=GREEN,
            rx=12,
            title_size=11.3,
            subtitle_size=9.6,
        )
    )
    parts.append(draw_polyline_arrow([(1252, 786), (1282, 786)], stroke=GREEN))
    parts.append(draw_final_node(1297, 786, r=12.5, stroke=GREEN, fill=GREEN))

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Sơ đồ Hoạt động Liên làn (UML 2.5 Activity Swimlane) - Quy trình E2E từ Bảng phẳng đến Cổng Gold",
        subtitle="4 Làn trách nhiệm · Xử lý song song & Duyệt vòng lặp HITL",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    svg_text = build_diagram()
    OUT_SVG.write_text(svg_text, encoding="utf-8")
    print(f"Wrote {OUT_SVG} ({len(svg_text):,} bytes)")


if __name__ == "__main__":
    main()
