"""Generate Diagram 01: UML 2.5 Use Case Diagram (`docs/diagrams/svg/01_use_case.svg`)."""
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
    FONT_FAMILY,
    GRAY,
    GREEN,
    GREEN_TINT,
    LIGHT_BG,
    NAVY,
    ORANGE,
    ORANGE_TINT,
    SUBTEXT,
    TEAL,
    TEAL_TINT,
    TEXT,
    WHITE,
    draw_actor,
    draw_pill_label,
    draw_polyline_arrow,
    draw_text_multiline,
    draw_use_case,
    ellipse_boundary_point,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "01_use_case.svg"

WIDTH = 1200
HEIGHT = 780


def _uc_rel(
    src: tuple[float, float, float, float],
    dst: tuple[float, float, float, float],
    stereotype: str,
    stroke: str = GRAY,
    guard: str = "",
    label_dx: float = 0.0,
    label_dy: float = 0.0,
) -> str:
    """Draw a dashed UML 2.5 «include» or «extend» dependency with open arrowhead between ellipses."""
    sx, sy, srx, sry = src
    dx, dy, drx, dry = dst
    p1 = ellipse_boundary_point(sx, sy, srx, sry, dx, dy, pad=1.5)
    p2 = ellipse_boundary_point(dx, dy, drx, dry, sx, sy, pad=2.5)
    mx = round((p1[0] + p2[0]) / 2 + label_dx, 2)
    my = round((p1[1] + p2[1]) / 2 + label_dy, 2)
    lbl: list[str] = [stereotype]
    if guard:
        lbl.append(guard)
    arrow_svg = draw_polyline_arrow(
        [p1, p2],
        marker_end="arrow-open",
        dashed=True,
        stroke=stroke,
        stroke_width=1.45,
        corner_radius=0,
    )
    pill_svg = draw_pill_label(
        mx,
        my,
        lbl,
        size=9.8,
        fill=stroke if stroke != GRAY else TEXT,
        bg=WHITE,
        border=BORDER,
        italic=True,
        pad_x=5.0,
        pad_y=2.0,
    )
    return f"{arrow_svg}\n{pill_svg}"


def _actor_assoc(
    actor_anchor: tuple[float, float],
    uc: tuple[float, float, float, float],
    stroke: str = GRAY,
    side: str = "auto",
) -> str:
    """Draw a clean undirected UML 2.5 Actor-to-UseCase solid association line."""
    ax, ay = actor_anchor
    cx, cy, rx, ry = uc
    if side == "left":
        # Anchor smoothly along the left arc of the ellipse so rays never clip neighbor rows
        dy_ratio = max(-0.45, min(0.45, (ay - cy) / 360.0))
        px = round(cx - rx * (1.0 - 0.14 * abs(dy_ratio)), 2)
        py = round(cy + ry * dy_ratio, 2)
        p_uc = (px, py)
    elif side == "right":
        dy_ratio = max(-0.45, min(0.45, (ay - cy) / 360.0))
        px = round(cx + rx * (1.0 - 0.14 * abs(dy_ratio)), 2)
        py = round(cy + ry * dy_ratio, 2)
        p_uc = (px, py)
    else:
        p_uc = ellipse_boundary_point(cx, cy, rx, ry, ax, ay, pad=1.0)
    return draw_polyline_arrow(
        [(ax, ay), p_uc],
        marker_end=None,
        dashed=False,
        stroke=stroke,
        stroke_width=1.45,
        corner_radius=0,
    )


def build_diagram() -> str:
    parts: list[str] = []

    # ------------------------------------------------------------------
    # 1. UML 2.5 System Boundary Box
    # ------------------------------------------------------------------
    bx, by, bw, bh = 192, 60, 804, 666
    parts.append(
        f'<g filter="url(#shadow)">'
        f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="10" fill="{LIGHT_BG}" stroke="none"/>'
        f"</g>"
    )
    parts.append(
        f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="10" '
        f'fill="{LIGHT_BG}" stroke="{NAVY}" stroke-width="2.0"/>'
    )
    # System Boundary Header Strip
    parts.append(
        f'<rect x="{bx}" y="{by}" width="{bw}" height="38" rx="10" fill="{NAVY}" stroke="none"/>'
        f'<rect x="{bx}" y="{by + 28}" width="{bw}" height="10" fill="{NAVY}" stroke="none"/>'
    )
    parts.append(
        draw_text_multiline(
            bx + bw / 2,
            by + 24,
            ["«system»  Vietnam HF Registry - Hệ thống Chất lượng Dữ liệu OMOP CDM 5.4"],
            size=13.0,
            weight="bold",
            fill=WHITE,
        )
    )

    # Subtle internal domain lane watermarks (right-aligned inside boundary so left actor lines never cross)
    parts.append(
        f'<line x1="{bx + 18}" y1="436" x2="{bx + bw - 18}" y2="436" '
        f'stroke="{BORDER}" stroke-width="1.1" stroke-dasharray="5,5"/>'
    )
    parts.append(
        draw_text_multiline(
            bx + bw - 20,
            113,
            ["PHÂN HỆ NẠP DỮ LIỆU, HÀI HÒA LƯỢC ĐỒ LAI & BENCHMARK"],
            size=9.3,
            weight="bold",
            fill=SUBTEXT,
            anchor="end",
        )
    )
    parts.append(
        draw_text_multiline(
            bx + bw - 20,
            453,
            ["PHÂN HỆ KIỂM ĐỊNH CHẤT LƯỢNG (DQ), GIÁM SÁT & PHÁT HÀNH CỔNG GOLD"],
            size=9.3,
            weight="bold",
            fill=SUBTEXT,
            anchor="end",
        )
    )

    # ------------------------------------------------------------------
    # 2. Define 12 Use Case Geometries: (cx, cy, rx, ry)
    #    Left Column (7 Use Cases): cx = 372
    #    Right Column (5 Use Cases): cx = 812
    # ------------------------------------------------------------------
    cx_l = 372
    rx_l, ry_l = 146, 25.5

    cx_r = 812
    rx_r, ry_r = 152, 27.5

    # Left Column Use Cases
    uc01 = (cx_l, 148, rx_l, ry_l)  # Chọn / Sinh nguồn bảng phẳng
    uc05 = (cx_l, 232, rx_l, ry_l)  # Chỉnh sửa Mapping & Dry-run HITL
    uc06 = (cx_l, 316, rx_l, ry_l)  # Nạp dữ liệu vào 4 bảng OMOP CDM
    uc12 = (cx_l, 400, rx_l, ry_l)  # Xem Benchmark mở rộng & Đánh giá
    uc09 = (cx_l, 494, rx_l, ry_l)  # Theo dõi Dashboard & Nhật ký động
    uc10 = (cx_l, 584, rx_l, ry_l)  # Duyệt đề xuất chất lượng
    uc11 = (cx_l, 674, rx_l, ry_l)  # Kiểm tra Cổng Gold & Phát hành

    # Right Column Use Cases
    uc02 = (cx_r, 154, rx_r, ry_r)  # Nạp Bronze & Phân tích Profile O(1)
    uc03 = (cx_r, 272, rx_r, ry_r)  # Hài hòa Schema lai 2 tầng
    uc04 = (cx_r, 390, rx_r, ry_r)  # Escalate LLM System-2 (fallback)
    uc07 = (cx_r, 514, rx_r, ry_r)  # Cấu hình bật/tắt 33 Luật SQL
    uc08 = (cx_r, 646, rx_r, ry_r)  # Chạy kiểm tra DQ nền (Rules + IQR/PSI/IF)

    # ------------------------------------------------------------------
    # 3. Actors (Left Primary Human Actors & Right External System Actors)
    # ------------------------------------------------------------------
    act_eng = (72, 250)
    act_stw = (74, 575)
    act_hosp = (1106, 154)
    act_ai = (1106, 331)

    parts.append(draw_actor(act_eng[0], act_eng[1], ["Data Engineer"], stroke=NAVY, label_size=11.5))
    parts.append(draw_actor(act_stw[0], act_stw[1], ["Data Steward /", "Bác sĩ"], stroke=GREEN, label_size=11.5))
    parts.append(
        draw_actor(
            act_hosp[0],
            act_hosp[1],
            ["Nguồn dữ liệu", "Bệnh viện", "(CSV / JSONL)"],
            stroke=BLUE,
            label_size=11.5,
        )
    )
    parts.append(
        draw_actor(
            act_ai[0],
            act_ai[1],
            ["External AI APIs", "(Liquid & Gemini)"],
            stroke=ORANGE,
            label_size=11.5,
        )
    )

    # ------------------------------------------------------------------
    # 4. Actor Associations (drawn before ellipses for clean layering;
    #    100% planar, zero crossings!)
    # ------------------------------------------------------------------
    eng_hand = (act_eng[0] + 30, act_eng[1] - 4)
    for target_uc in (uc01, uc05, uc06, uc12, uc09):
        parts.append(_actor_assoc(eng_hand, target_uc, stroke=NAVY, side="left"))

    stw_hand = (act_stw[0] + 22, act_stw[1] - 2)
    for target_uc in (uc09, uc10, uc11):
        parts.append(_actor_assoc(stw_hand, target_uc, stroke=GREEN, side="left"))

    hosp_hand = (act_hosp[0] - 22, act_hosp[1] - 2)
    parts.append(_actor_assoc(hosp_hand, uc02, stroke=BLUE, side="right"))

    ai_hand = (act_ai[0] - 22, act_ai[1] - 2)
    parts.append(_actor_assoc(ai_hand, uc03, stroke=BLUE, side="right"))
    parts.append(_actor_assoc(ai_hand, uc04, stroke=ORANGE, side="right"))

    # ------------------------------------------------------------------
    # 5. Render All 12 Use Case Ellipses
    # ------------------------------------------------------------------
    use_cases_spec = [
        (uc01, ["Chọn / Sinh nguồn", "bảng phẳng"], WHITE, BLUE),
        (uc02, ["Nạp Bronze & Phân tích", "Profile O(1)"], BLUE_TINT, BLUE),
        (uc03, ["Hài hòa Schema", "lai 2 tầng (System-1 + Solver)"], BLUE_TINT, BLUE),
        (uc04, ["Escalate LLM System-2", "(fallback cột mơ hồ)"], ORANGE_TINT, ORANGE),
        (uc05, ["Chỉnh sửa Mapping &", "Dry-run HITL (pg_temp)"], WHITE, BLUE),
        (uc06, ["Nạp dữ liệu vào", "4 bảng OMOP CDM"], WHITE, BLUE),
        (uc12, ["Xem Benchmark mở rộng", "& Đánh giá (10K - 1M)"], WHITE, NAVY),
        (uc07, ["Cấu hình bật / tắt", "33 Luật SQL"], TEAL_TINT, TEAL),
        (uc08, ["Chạy kiểm tra DQ nền", "(Rules + IQR / PSI / IF)"], TEAL_TINT, TEAL),
        (uc09, ["Theo dõi Dashboard &", "Nhật ký động (3s)"], WHITE, TEAL),
        (uc10, ["Duyệt đề xuất", "chất lượng dữ liệu"], GREEN_TINT, GREEN),
        (uc11, ["Kiểm tra Cổng Gold", "& Phát hành Snapshot"], GREEN_TINT, GREEN),
    ]
    for (cx, cy, rx, ry), lines, fill, stroke in use_cases_spec:
        parts.append(draw_use_case(cx, cy, rx, ry, lines, fill=fill, stroke=stroke, size=11.3))

    # ------------------------------------------------------------------
    # 6. UML 2.5 «include» and «extend» Dependencies (zero crossings)
    # ------------------------------------------------------------------
    # UC06 (Nạp 4 bảng OMOP CDM) includes UC05 (Chỉnh sửa Mapping & Dry-run HITL)
    parts.append(_uc_rel(uc06, uc05, "«include»", stroke=BLUE, label_dx=46))

    # UC05 (Chỉnh sửa Mapping & Dry-run HITL) includes UC03 (Hài hòa Schema lai 2 tầng)
    parts.append(_uc_rel(uc05, uc03, "«include»", stroke=BLUE))

    # UC03 (Hài hòa Schema lai 2 tầng) includes UC02 (Nạp Bronze & Phân tích Profile O(1))
    parts.append(_uc_rel(uc03, uc02, "«include»", stroke=BLUE))

    # UC04 (Escalate LLM System-2) extends UC03 when System-1 uncertainty triggers
    parts.append(
        _uc_rel(
            uc04,
            uc03,
            "«extend»",
            stroke=ORANGE,
            guard="[p < 0.80 | biên < 0.20]",
        )
    )

    # UC07 (Cấu hình bật/tắt 33 Luật SQL) extends UC09 (Dashboard drawer) & UC08 (DQ Run)
    parts.append(_uc_rel(uc07, uc09, "«extend»", stroke=TEAL))
    parts.append(
        _uc_rel(
            uc07,
            uc08,
            "«extend»",
            stroke=TEAL,
            guard="[ghi đè rule_override]",
        )
    )

    # UC10 (Duyệt đề xuất chất lượng) extends UC09 (Dashboard review drawer)
    parts.append(_uc_rel(uc10, uc09, "«extend»", stroke=GREEN, label_dx=46))

    # UC11 (Kiểm tra Cổng Gold & Phát hành) includes UC08 (Chạy kiểm tra DQ nền)
    parts.append(_uc_rel(uc11, uc08, "«include»", stroke=GREEN))

    # ------------------------------------------------------------------
    # 7. Compact Academic UML 2.5 Legend Bar at Bottom
    # ------------------------------------------------------------------
    ly = 741
    parts.append(
        f'<rect x="118" y="{ly}" width="964" height="28" rx="6" '
        f'fill="{WHITE}" stroke="{BORDER}" stroke-width="1.1"/>'
    )
    # Association sample
    parts.append(
        f'<line x1="138" y1="{ly + 14}" x2="174" y2="{ly + 14}" stroke="{NAVY}" stroke-width="1.6"/>'
        f'<text x="182" y="{ly + 18}" font-family="{FONT_FAMILY}" font-size="10.3" fill="{TEXT}">Liên kết Tác nhân</text>'
    )
    # «include» sample
    parts.append(
        draw_polyline_arrow(
            [(306, ly + 14), (350, ly + 14)],
            marker_end="arrow-open",
            dashed=True,
            stroke=BLUE,
            stroke_width=1.5,
        )
    )
    parts.append(
        f'<text x="358" y="{ly + 18}" font-family="{FONT_FAMILY}" font-size="10.3" fill="{TEXT}">'
        f'<tspan font-style="italic" font-weight="bold" fill="{BLUE}">«include»</tspan> Bắt buộc bao hàm</text>'
    )
    # «extend» sample
    parts.append(
        draw_polyline_arrow(
            [(538, ly + 14), (582, ly + 14)],
            marker_end="arrow-open",
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.5,
        )
    )
    parts.append(
        f'<text x="590" y="{ly + 18}" font-family="{FONT_FAMILY}" font-size="10.3" fill="{TEXT}">'
        f'<tspan font-style="italic" font-weight="bold" fill="{ORANGE}">«extend»</tspan> Mở rộng có điều kiện</text>'
    )
    # Color badges
    badges = [
        (788, BLUE, "Nạp & Hài hòa"),
        (900, TEAL, "Kiểm định DQ"),
        (1008, GREEN, "Cổng Gold"),
    ]
    for bx_dot, b_col, b_txt in badges:
        parts.append(f'<circle cx="{bx_dot}" cy="{ly + 14}" r="4.5" fill="{b_col}"/>')
        parts.append(
            draw_text_multiline(
                bx_dot + 9,
                ly + 18,
                [b_txt],
                size=10.2,
                fill=SUBTEXT,
                anchor="start",
            )
        )

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Sơ đồ Use Case (UML 2.5) - Hệ thống Hài hòa Lược đồ & Kiểm định Chất lượng OMOP CDM 5.4",
        subtitle="4 Tác nhân · 12 Ca sử dụng",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    svg_text = build_diagram()
    OUT_SVG.write_text(svg_text, encoding="utf-8")
    print(f"Wrote {OUT_SVG} ({len(svg_text):,} bytes)")


if __name__ == "__main__":
    main()
