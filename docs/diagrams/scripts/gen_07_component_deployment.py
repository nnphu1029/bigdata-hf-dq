"""Generate Diagram 07: UML 2.5 Component & Deployment Diagram (`docs/diagrams/svg/07_component_deployment.svg`)."""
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
    SUBTEXT,
    TEAL,
    TEAL_TINT,
    TEXT,
    WHITE,
    draw_box,
    draw_component,
    draw_node_3d,
    draw_polyline_arrow,
    draw_text_multiline,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "07_component_deployment.svg"

WIDTH = 1380
HEIGHT = 840


def _draw_legend(y: float) -> str:
    """Render a compact UML 2.5 Component & Deployment legend bar at the bottom."""
    bx, bw, bh = 20.0, WIDTH - 40.0, 36.0
    cy = y + 18.0
    parts = [
        f'<rect x="{bx}" y="{y}" width="{bw}" height="{bh}" rx="6" '
        f'fill="{LIGHT_BG}" stroke="{BORDER}" stroke-width="1.2"/>',
        draw_text_multiline(
            bx + 14, y + 22, ["Chú giải Triển khai UML 2.5:"], size=10.6, weight="bold", fill=NAVY, anchor="start"
        ),
    ]
    items = [
        (225, 282, None, "arrow-solid", False, BLUE, "Giao tiếp mạng / CSDL (TCP/HTTP/SQL)"),
        (560, 617, None, "arrow-solid", False, ORANGE, "Gọi API ngoài (HTTPS REST JSON)"),
        (855, 912, None, "arrow-open", True, TEAL, "Phụ thuộc nội bộ giữa thành phần"),
        (1140, 1197, None, "arrow-solid", True, GREEN, "Đọc / Ghi tệp cục bộ"),
    ]
    for x1, x2, ms, me, dashed, col, lbl in items:
        parts.append(
            draw_polyline_arrow(
                [(x1, cy), (x2, cy)],
                marker_start=ms,
                marker_end=me,
                dashed=dashed,
                stroke=col,
                stroke_width=1.55,
                corner_radius=0,
            )
        )
        parts.append(draw_text_multiline(x2 + 10, y + 22, [lbl], size=10.1, fill=TEXT, anchor="start"))
    return "\n".join(parts)


def build_svg() -> str:
    parts: list[str] = []

    # -----------------------------------------------------------------------
    # 1. Top-level Deployment Nodes (3D cuboids)
    # -----------------------------------------------------------------------
    # Node 1: Client Browser (Left)
    parts.append(
        draw_node_3d(
            20, 108, 220, 468,
            title="Client Browser",
            stereotype="device",
            sub="Trình duyệt Web (End-User)",
            fill=BLUE_TINT,
            stroke=NAVY,
            depth=13,
            align_top=True,
        )
    )

    # Node 2: Local / Docker Host (Center)
    parts.append(
        draw_node_3d(
            360, 78, 624, 700,
            title="Local / Docker Host",
            stereotype="device",
            sub="Máy chủ triển khai cục bộ (Linux / Docker Compose)",
            fill=LIGHT_BG,
            stroke=NAVY,
            depth=14,
            align_top=True,
        )
    )

    # Node 3: External Cloud Services (Right)
    parts.append(
        draw_node_3d(
            1108, 108, 240, 514,
            title="External Cloud Services",
            stereotype="cloud",
            sub="TLS 1.3 · Xác thực API Key",
            fill=ORANGE_TINT,
            stroke=ORANGE,
            depth=13,
            align_top=True,
        )
    )

    # -----------------------------------------------------------------------
    # 2. Nested Containers inside Node 2 (Local / Docker Host)
    # -----------------------------------------------------------------------
    # 2A. Python 3.12 Execution Environment
    parts.append(
        draw_node_3d(
            378, 154, 582, 356,
            title="Python 3.12 Runtime",
            stereotype="executionEnvironment",
            sub="Virtualenv (.venv) · SQLAlchemy · Pandas · Scikit-learn · httpx",
            fill=WHITE,
            stroke=BLUE,
            depth=10,
            align_top=True,
        )
    )

    # 2B. Docker Container: hf-postgres
    parts.append(
        draw_node_3d(
            378, 578, 320, 184,
            title="Docker: hf-postgres",
            stereotype="container",
            sub="PostgreSQL 16 (127.0.0.1:5432)",
            fill=TEAL_TINT,
            stroke=TEAL,
            depth=10,
            align_top=True,
        )
    )

    # 2C. Local Filesystem Artifact Store
    parts.append(
        draw_node_3d(
            720, 578, 240, 184,
            title="Local Filesystem",
            stereotype="artifact",
            sub="Lưu trữ tệp cục bộ (Read/Write)",
            fill=GREEN_TINT,
            stroke=GREEN,
            depth=10,
            align_top=True,
        )
    )

    # -----------------------------------------------------------------------
    # 3. Components inside Node 1 (Client Browser)
    # -----------------------------------------------------------------------
    parts.append(
        draw_component(
            36, 188, 188, 74,
            name="Streamlit Web UI",
            stereotype="presentation",
            sub="Giao diện 3 trang + Drawers",
            fill=WHITE,
            stroke=BLUE,
        )
    )

    views = [
        ("Dashboard", "Tổng quan DQ, xu hướng, Gold Gate"),
        ("Nạp & Harmonize", "Upload CSV/JSONL, Mapping & Dry-run"),
        ("Benchmark", "Đánh giá System-1 / Hybrid / LLM"),
        ("Drawers Luật & Duyệt", "Bật/tắt 33 luật SQL & Proposal"),
    ]
    vy = 280.0
    for title, desc in views:
        parts.append(
            draw_box(
                36, vy, 188, 60,
                title=title,
                subtitle_lines=[desc],
                fill=WHITE,
                stroke=BORDER,
                rx=6,
                shadow=False,
                title_size=11.0,
                subtitle_size=9.4,
                title_fill=NAVY,
            )
        )
        vy += 70.0

    # Security & runtime note below Node 1 (balances bottom-left space)
    parts.append(
        draw_box(
            20, 606, 220, 172,
            title="Ràng buộc An toàn & Khóa",
            subtitle_lines=[
                "• PostgreSQL chỉ bind 127.0.0.1",
                "• Khóa tư vấn (Advisory Lock):",
                "  482621 (duyệt) & 482622 (đo)",
                "• Không sửa trực tiếp bảng cdm.*",
                "• Dry-run trên bảng tạm pg_temp",
                "• API Key nạp qua biến môi trường",
            ],
            fill=LIGHT_BG,
            stroke=GRAY,
            header_fill=NAVY,
            rx=6,
            shadow=False,
            title_size=10.8,
            subtitle_size=9.4,
            subtitle_align="start",
        )
    )

    # -----------------------------------------------------------------------
    # 4. Components inside Python 3.12 Runtime
    # -----------------------------------------------------------------------
    c_ui = (394.0, 222.0, 250.0, 74.0)
    c_agent = (692.0, 222.0, 252.0, 74.0)
    c_pipe = (394.0, 322.0, 250.0, 74.0)
    c_stub = (692.0, 322.0, 252.0, 74.0)
    c_rules = (394.0, 420.0, 550.0, 74.0)

    parts.append(
        draw_component(
            *c_ui,
            name="Streamlit UI",
            stereotype="component",
            sub="apps/review_app.py · apps/views/*",
            fill=BLUE_TINT,
            stroke=BLUE,
        )
    )
    parts.append(
        draw_component(
            *c_agent,
            name="Hybrid Harmonization Agent",
            stereotype="component",
            sub="agent/harmonizer/* (Sys1 · Solver · Sys2)",
            fill=ORANGE_TINT,
            stroke=ORANGE,
        )
    )
    parts.append(
        draw_component(
            *c_pipe,
            name="Pipeline & UI Backend",
            stereotype="component",
            sub="hf_omop_demo/* (pipeline, ui_backend, gold)",
            fill=TEAL_TINT,
            stroke=TEAL,
        )
    )
    parts.append(
        draw_component(
            *c_stub,
            name="Proposal & Review Stub",
            stereotype="component",
            sub="agent/cdm_stub.py (SQL Preview & Duyệt)",
            fill=TEAL_TINT,
            stroke=TEAL,
        )
    )
    parts.append(
        draw_component(
            *c_rules,
            name="SQL Rules (33) & ML Detectors (IQR / PSI / Isolation Forest)",
            stereotype="component",
            sub="rules/omop.py (33 luật kiểm định OMOP) · ml/phase3_models.py (thống kê & bất thường)",
            fill=GREEN_TINT,
            stroke=GREEN,
        )
    )

    # -----------------------------------------------------------------------
    # 5. Components inside Docker: hf-postgres & Local Filesystem
    # -----------------------------------------------------------------------
    parts.append(
        draw_component(
            394, 654, 288, 92,
            name="hfregistry",
            stereotype="database",
            sub=["Schemas: bronze · cdm (OMOP 5.4)", "analytics · gold · dq_config"],
            fill=WHITE,
            stroke=TEAL,
        )
    )

    parts.append(
        draw_box(
            735, 652, 210, 44,
            title="outputs/runs/",
            subtitle_lines=["Parquet, JSONL, Benchmark CSV"],
            fill=WHITE,
            stroke=GREEN,
            rx=5,
            shadow=False,
            title_size=10.8,
            subtitle_size=9.5,
        )
    )
    parts.append(
        draw_box(
            735, 706, 210, 44,
            title="rules/rule_catalog.csv",
            subtitle_lines=["Danh mục 33 luật SQL & mức độ"],
            fill=WHITE,
            stroke=GREEN,
            rx=5,
            shadow=False,
            title_size=10.8,
            subtitle_size=9.5,
        )
    )

    # -----------------------------------------------------------------------
    # 6. Components inside Node 3 (External Cloud Services)
    # -----------------------------------------------------------------------
    s_liq = (1122.0, 188.0, 212.0, 126.0)
    s_gai = (1122.0, 344.0, 212.0, 126.0)

    parts.append(
        draw_component(
            *s_liq,
            name="Liquid AI Decision API",
            stereotype="service",
            sub=[
                "System-1 · d1.3-ultra",
                "/decisions/v1/systemone",
                "Chấm xác suất ánh xạ cột",
            ],
            fill=WHITE,
            stroke=ORANGE,
        )
    )
    parts.append(
        draw_component(
            *s_gai,
            name="Google AI Studio API",
            stereotype="service",
            sub=[
                "System-2 · gemini-3.5-flash-lite",
                ":generateContent (JSON)",
                "Giải quyết cột mơ hồ",
            ],
            fill=WHITE,
            stroke=ORANGE,
        )
    )
    parts.append(
        draw_box(
            1122, 498, 212, 102,
            title="Backend Dự phòng (Tùy chọn)",
            subtitle_lines=[
                "• Kaggle HTTP (/v1/decide, d1-2B)",
                "• OpenAI-Compatible (vLLM / FPT)",
                "• Heuristic Offline (không cần mạng)",
            ],
            fill=WHITE,
            stroke=GRAY,
            rx=6,
            dashed=True,
            shadow=False,
            title_size=10.4,
            subtitle_size=9.3,
            subtitle_align="start",
        )
    )

    # -----------------------------------------------------------------------
    # 7. Protocol & Component Connectors (zero overlap, clean pill labels)
    # -----------------------------------------------------------------------
    # 7a. Client Browser <-> Streamlit UI (HTTP / WebSocket :8501)
    parts.append(
        draw_polyline_arrow(
            [(224, 232), (394, 232)],
            marker_start="arrow-solid",
            marker_end="arrow-solid",
            stroke=BLUE,
            stroke_width=1.7,
            label=["HTTP / WebSocket", "(cổng 8501)"],
            label_pos=(306, 204),
            label_size=9.2,
            label_weight="bold",
            label_border=BORDER,
            corner_radius=0,
        )
    )

    # 7b. Internal component dependencies inside Python 3.12 Runtime
    # Streamlit UI -> Hybrid Harmonization Agent
    parts.append(
        draw_polyline_arrow(
            [(c_ui[0] + c_ui[2], 259), (c_agent[0], 259)],
            marker_end="arrow-open",
            dashed=True,
            stroke=TEAL,
            stroke_width=1.5,
            corner_radius=0,
        )
    )
    # Streamlit UI -> Pipeline & UI Backend
    parts.append(
        draw_polyline_arrow(
            [(519, c_ui[1] + c_ui[3]), (519, c_pipe[1])],
            marker_end="arrow-open",
            dashed=True,
            stroke=TEAL,
            stroke_width=1.5,
            corner_radius=0,
        )
    )
    # Pipeline & UI Backend -> Proposal & Review Stub
    parts.append(
        draw_polyline_arrow(
            [(c_pipe[0] + c_pipe[2], 359), (c_stub[0], 359)],
            marker_end="arrow-open",
            dashed=True,
            stroke=TEAL,
            stroke_width=1.5,
            corner_radius=0,
        )
    )
    # Pipeline & UI Backend -> SQL Rules & ML
    parts.append(
        draw_polyline_arrow(
            [(519, c_pipe[1] + c_pipe[3]), (519, c_rules[1])],
            marker_end="arrow-open",
            dashed=True,
            stroke=TEAL,
            stroke_width=1.5,
            corner_radius=0,
        )
    )

    # 7c. Python 3.12 Runtime <-> Docker: hf-postgres (gap y=510..568)
    parts.append(
        draw_polyline_arrow(
            [(460, 510), (460, 568)],
            marker_start="arrow-solid",
            marker_end="arrow-solid",
            stroke=TEAL,
            stroke_width=1.7,
            label="SQLAlchemy / psycopg2",
            label_pos=(460, 539),
            label_size=9.4,
            label_weight="bold",
            label_border=BORDER,
            corner_radius=0,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(626, 510), (626, 568)],
            marker_end="arrow-solid",
            stroke=BLUE,
            stroke_width=1.65,
            label="COPY FROM STDIN",
            label_pos=(626, 539),
            label_size=9.3,
            label_weight="bold",
            label_border=BORDER,
            corner_radius=0,
        )
    )

    # 7d. Python 3.12 Runtime <-> Local Filesystem
    parts.append(
        draw_polyline_arrow(
            [(840, 510), (840, 568)],
            marker_start="arrow-solid",
            marker_end="arrow-solid",
            dashed=True,
            stroke=GREEN,
            stroke_width=1.65,
            label="Parquet / CSV I/O",
            label_pos=(840, 539),
            label_size=9.4,
            label_weight="bold",
            label_border=BORDER,
            corner_radius=0,
        )
    )

    # 7e. Hybrid Harmonization Agent -> External Cloud Services (Gutter 2-3: x=998..1108)
    parts.append(
        draw_polyline_arrow(
            [(c_agent[0] + c_agent[2], 246), (s_liq[0], 246)],
            marker_end="arrow-solid",
            stroke=ORANGE,
            stroke_width=1.75,
            label=["HTTPS REST JSON", "(System-1)"],
            label_pos=(1053, 222),
            label_size=9.1,
            label_weight="bold",
            label_border=BORDER,
            corner_radius=0,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(c_agent[0] + c_agent[2], 274), (1053, 274), (1053, 407), (s_gai[0], 407)],
            marker_end="arrow-solid",
            stroke=ORANGE,
            stroke_width=1.75,
            label=["HTTPS REST JSON", "(System-2 LLM)"],
            label_pos=(1053, 354),
            label_size=9.1,
            label_weight="bold",
            label_border=BORDER,
            corner_radius=6,
        )
    )

    # -----------------------------------------------------------------------
    # 8. Bottom Legend Bar
    # -----------------------------------------------------------------------
    parts.append(_draw_legend(794))

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Component & Deployment Diagram 07 - Triển khai Hệ thống & Giao diện Thành phần",
        subtitle="UML 2.5 · Client Browser, Python 3.12 Runtime, Docker PostgreSQL 16 & Cloud APIs",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    OUT_SVG.write_text(build_svg(), encoding="utf-8")
    print(f"Generated {OUT_SVG} ({WIDTH}x{HEIGHT})")


if __name__ == "__main__":
    main()
