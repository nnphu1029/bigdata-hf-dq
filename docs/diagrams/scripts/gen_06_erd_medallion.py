"""Generate Diagram 06: Medallion ERD (`docs/diagrams/svg/06_erd_medallion.svg`)."""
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
    TEAL,
    TEAL_TINT,
    TEXT,
    WHITE,
    draw_box,
    draw_erd_table,
    draw_polyline_arrow,
    draw_text_multiline,
    erd_table_height,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "06_erd_medallion.svg"

WIDTH = 1520
HEIGHT = 1020


def _draw_zone(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle: str,
    fill: str,
    header_fill: str,
    stroke: str,
) -> str:
    """Render a Medallion layer column container with colored banner."""
    hdr_h = 40.0
    return "\n".join(
        [
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>',
            f'<rect x="{x}" y="{y}" width="{w}" height="{hdr_h}" rx="8" fill="{header_fill}" stroke="none"/>',
            f'<rect x="{x}" y="{y + hdr_h - 8}" width="{w}" height="8" fill="{header_fill}" stroke="none"/>',
            draw_text_multiline(
                x + w / 2, y + 17, [title], size=12.0, weight="bold", fill=WHITE
            ),
            draw_text_multiline(
                x + w / 2, y + 32, [subtitle], size=9.8, fill="#F1F5F9"
            ),
        ]
    )


def _draw_legend(y: float) -> str:
    """Render a Crow's Foot & Medallion schema legend bar at the bottom."""
    bx, bw, bh = 16.0, WIDTH - 32.0, 36.0
    cy = y + 18.0
    parts = [
        f'<rect x="{bx}" y="{y}" width="{bw}" height="{bh}" rx="6" '
        f'fill="{LIGHT_BG}" stroke="{BORDER}" stroke-width="1.2"/>',
        draw_text_multiline(
            bx + 14, y + 22, ["Chú giải Crow's Foot:"], size=10.6, weight="bold", fill=NAVY, anchor="start"
        ),
    ]
    items = [
        (178, 240, "crow-one", "crow-zero-many", False, BLUE, "1 : 0..* (Khóa ngoại FK)"),
        (430, 492, "crow-one", "crow-zero-one", False, TEAL, "1 : 0..1 (Đề xuất / Phát hành)"),
        (715, 777, "crow-one", "crow-zero-many", True, GRAY, "Liên kết logic / tùy chọn"),
        (985, 1047, None, "arrow-solid", True, ORANGE, "Luồng ETL / Snapshot"),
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
        parts.append(draw_text_multiline(x2 + 10, y + 22, [lbl], size=10.2, fill=TEXT, anchor="start"))

    # PK / FK badge mini-legend on the right
    parts.append(
        f'<rect x="1225" y="{y + 10}" width="26" height="15" rx="3" fill="#FEF3C7" stroke="#F59E0B" stroke-width="0.9"/>'
        + draw_text_multiline(1238, y + 21, ["PK"], size=8.8, weight="bold", fill="#B45309")
        + draw_text_multiline(1258, y + 22, ["Khóa chính"], size=10.2, fill=TEXT, anchor="start")
        + f'<rect x="1348" y="{y + 10}" width="26" height="15" rx="3" fill="#E0F2FE" stroke="#7DD3FC" stroke-width="0.9"/>'
        + draw_text_multiline(1361, y + 21, ["FK"], size=8.8, weight="bold", fill=BLUE)
        + draw_text_multiline(1381, y + 22, ["Khóa ngoại"], size=10.2, fill=TEXT, anchor="start")
    )
    return "\n".join(parts)


def build_svg() -> str:
    parts: list[str] = []

    zone_y = 58.0
    zone_h = 904.0

    # -----------------------------------------------------------------------
    # 1. Four Medallion Layer Zones
    # -----------------------------------------------------------------------
    # Zone 1: Bronze (x=16..260, w=244)
    parts.append(
        _draw_zone(
            16, zone_y, 244, zone_h,
            "1. Tầng Bronze (Thô)", "bronze.* · Nhật ký nạp nguồn",
            ORANGE_TINT, ORANGE, ORANGE,
        )
    )
    # Zone 2: Silver OMOP CDM (x=290..602, w=312)
    parts.append(
        _draw_zone(
            290, zone_y, 312, zone_h,
            "2. Tầng Silver - OMOP CDM 5.4", "cdm.* (4 bảng lâm sàng chuẩn hóa)",
            BLUE_TINT, BLUE, BLUE,
        )
    )
    # Zone 3: Analytics & Governance (x=640..1206, w=566)
    parts.append(
        _draw_zone(
            640, zone_y, 566, zone_h,
            "3. Tầng Analytics & Quản trị DQ", "analytics.* (Lịch sử chạy, lỗi, đề xuất, luật & log)",
            TEAL_TINT, TEAL, TEAL,
        )
    )
    # Zone 4: Gold Releases (x=1238..1504, w=266)
    parts.append(
        _draw_zone(
            1238, zone_y, 266, zone_h,
            "4. Tầng Gold (Phát hành)", "gold.* (Bản chụp đạt ngưỡng DQ)",
            GREEN_TINT, GREEN, GREEN,
        )
    )

    # -----------------------------------------------------------------------
    # 2. Table Definitions & Dynamic Placement via erd_table_height()
    #    Note: uml_common._parse_erd_col expects (name, type) or (name, type, key)
    # -----------------------------------------------------------------------
    # --- Zone 1: Bronze ---
    b_x, b_w, b_rh = 27.0, 222.0, 19.0
    t_raw_cols = [
        ("row_id (ctid)", "TID", "PK"),
        ("col_1 .. col_N", "TEXT"),
        ("(schema động)", "CSV/JSONL"),
    ]
    t_raw_y = 114.0
    t_raw_h = erd_table_height(t_raw_cols, row_h=b_rh)

    t_up_cols = [
        ("upload_id", "VARCHAR(36)", "PK"),
        ("source_name", "TEXT"),
        ("target_table", "TEXT"),
        ("row_count", "BIGINT"),
        ("column_count", "INT"),
        ("uploaded_at", "TIMESTAMPTZ"),
    ]
    t_up_y = round(t_raw_y + t_raw_h + 36, 1)
    t_up_h = erd_table_height(t_up_cols, row_h=b_rh)

    t_demo_cols = [
        ("singleton", "BOOLEAN", "PK"),
        ("revision", "TEXT"),
    ]
    t_demo_y = round(t_up_y + t_up_h + 34, 1)
    t_demo_h = erd_table_height(t_demo_cols, row_h=b_rh)

    dqcfg_y = round(t_demo_y + t_demo_h + 44, 1)
    dqcfg_h = 132.0

    # --- Zone 2: OMOP CDM (left 28px inside zone reserved for FK spine) ---
    c_x, c_w, c_rh = 318.0, 272.0, 18.5
    t_per_cols = [
        ("person_id", "INT", "PK"),
        ("gender_concept_id", "INT"),
        ("year_of_birth", "INT"),
        ("care_site_id", "INT"),
        ("person_source_value", "VARCHAR"),
        ("gender_source_value", "VARCHAR"),
    ]
    t_per_y = 112.0
    t_per_h = erd_table_height(t_per_cols, row_h=c_rh)

    t_cond_cols = [
        ("condition_occurrence_id", "INT", "PK"),
        ("person_id", "INT", "FK"),
        ("condition_concept_id", "INT"),
        ("condition_start_date", "DATE"),
        ("condition_end_date", "DATE"),
        ("condition_source_value", "VARCHAR"),
    ]
    t_cond_y = round(t_per_y + t_per_h + 34, 1)
    t_cond_h = erd_table_height(t_cond_cols, row_h=c_rh)

    t_meas_cols = [
        ("measurement_id", "INT", "PK"),
        ("person_id", "INT", "FK"),
        ("measurement_concept_id", "INT"),
        ("measurement_date", "DATE"),
        ("value_as_number", "DOUBLE"),
        ("unit_source_value", "VARCHAR"),
        ("range_low / range_high", "DOUBLE"),
    ]
    t_meas_y = round(t_cond_y + t_cond_h + 34, 1)
    t_meas_h = erd_table_height(t_meas_cols, row_h=c_rh)

    t_drug_cols = [
        ("drug_exposure_id", "INT", "PK"),
        ("person_id", "INT", "FK"),
        ("drug_concept_id", "INT"),
        ("drug_exposure_start_date", "DATE"),
        ("drug_exposure_end_date", "DATE"),
        ("days_supply / refills", "INT"),
        ("drug_source_value", "VARCHAR"),
    ]
    t_drug_y = round(t_meas_y + t_meas_h + 34, 1)
    t_drug_h = erd_table_height(t_drug_cols, row_h=c_rh)

    # --- Zone 3: Analytics (2 sub-columns: 3A left, 3B right; gutter x=906..942) ---
    a1_x, a1_w, a_rh = 652.0, 254.0, 18.0
    a2_x, a2_w = 944.0, 250.0

    t_run_cols = [
        ("run_id", "VARCHAR(36)", "PK"),
        ("status", "VARCHAR(20)"),
        ("started_at", "TIMESTAMPTZ"),
        ("finished_at", "TIMESTAMPTZ"),
        ("summary_json", "TEXT"),
    ]
    t_run_y = 122.0
    t_run_h = erd_table_height(t_run_cols, row_h=a_rh)

    t_iss_cols = [
        ("run_id", "VARCHAR(36)", "PK,FK"),
        ("issue_id", "VARCHAR(40)", "PK"),
        ("person_id", "BIGINT", "FK"),
        ("rule_id", "VARCHAR(100)"),
        ("severity", "VARCHAR(20)"),
        ("table_name", "VARCHAR(80)"),
        ("record_id", "VARCHAR(100)"),
        ("evidence_json", "TEXT"),
    ]
    t_iss_y = round(t_run_y + t_run_h + 34, 1)
    t_iss_h = erd_table_height(t_iss_cols, row_h=a_rh)

    t_harm_cols = [
        ("harmonization_id", "VARCHAR(36)", "PK"),
        ("mode", "VARCHAR(30)"),
        ("system1_backend", "VARCHAR(80)"),
        ("system2_backend", "VARCHAR(80)"),
        ("mapping_spec_json", "TEXT"),
        ("cdm_counts_json", "TEXT"),
        ("status", "VARCHAR(20)"),
    ]
    t_harm_y = round(t_iss_y + t_iss_h + 34, 1)
    t_harm_h = erd_table_height(t_harm_cols, row_h=a_rh)

    t_log_cols = [
        ("id", "BIGSERIAL", "PK"),
        ("ts", "TIMESTAMPTZ"),
        ("level", "VARCHAR(16)"),
        ("source", "VARCHAR(40)"),
        ("run_id", "VARCHAR(36)", "FK"),
        ("message", "TEXT"),
    ]
    t_log_y = round(t_harm_y + t_harm_h + 34, 1)
    t_log_h = erd_table_height(t_log_cols, row_h=a_rh)

    # Sub-col 3B
    t_grp_cols = [
        ("run_id", "VARCHAR(36)", "PK,FK"),
        ("group_id", "VARCHAR(40)", "PK"),
        ("rule_id", "VARCHAR(100)"),
        ("severity", "VARCHAR(20)"),
        ("issue_count", "INT"),
        ("person_count", "INT"),
    ]
    t_grp_y = 122.0
    t_grp_h = erd_table_height(t_grp_cols, row_h=a_rh)

    t_prop_cols = [
        ("run_id", "VARCHAR(36)", "PK,FK"),
        ("group_id", "VARCHAR(40)", "PK,FK"),
        ("status", "TEXT"),
        ("reviewer", "TEXT"),
        ("sql_preview", "TEXT"),
        ("reviewed_at", "TIMESTAMPTZ"),
    ]
    t_prop_y = round(t_grp_y + t_grp_h + 34, 1)
    t_prop_h = erd_table_height(t_prop_cols, row_h=a_rh)

    t_rs_cols = [
        ("run_id", "VARCHAR(36)", "PK,FK"),
        ("rule_id", "VARCHAR(100)", "PK"),
        ("enabled", "BOOLEAN"),
        ("issue_count", "BIGINT"),
        ("duration_ms", "DOUBLE"),
    ]
    t_rs_y = round(t_prop_y + t_prop_h + 28, 1)
    t_rs_h = erd_table_height(t_rs_cols, row_h=a_rh)

    t_qm_cols = [
        ("run_id", "VARCHAR(36)", "PK,FK"),
        ("table_name", "VARCHAR(80)", "PK"),
        ("field_name", "VARCHAR(80)", "PK"),
        ("row_count", "BIGINT"),
        ("missing_rate", "DOUBLE"),
    ]
    t_qm_y = round(t_rs_y + t_rs_h + 28, 1)
    t_qm_h = erd_table_height(t_qm_cols, row_h=a_rh)

    t_ov_cols = [
        ("rule_id", "VARCHAR(100)", "PK"),
        ("enabled", "BOOLEAN"),
        ("updated_at", "TIMESTAMPTZ"),
    ]
    t_ov_y = round(t_qm_y + t_qm_h + 28, 1)
    t_ov_h = erd_table_height(t_ov_cols, row_h=a_rh)

    # --- Zone 4: Gold (left 22px inside zone reserved for release FK spine) ---
    g_x, g_w, g_rh = 1260.0, 234.0, 18.0
    t_rel_cols = [
        ("run_id", "VARCHAR(36)", "PK,FK"),
        ("released_at", "TIMESTAMPTZ"),
        ("threshold", "INT"),
        ("person_count", "INT"),
    ]
    t_rel_y = 122.0
    t_rel_h = erd_table_height(t_rel_cols, row_h=g_rh)

    t_gp_cols = [
        ("release_run_id", "VARCHAR(36)", "FK"),
        ("person_id", "INT", "PK"),
        ("gender, yob, ...", "snapshot"),
    ]
    t_gp_y = round(t_rel_y + t_rel_h + 44, 1)
    t_gp_h = erd_table_height(t_gp_cols, row_h=g_rh)

    t_gc_cols = [
        ("release_run_id", "VARCHAR(36)", "FK"),
        ("condition_occ_id", "INT", "PK"),
        ("person_id, icd, ...", "snapshot"),
    ]
    t_gc_y = round(t_gp_y + t_gp_h + 28, 1)
    t_gc_h = erd_table_height(t_gc_cols, row_h=g_rh)

    t_gm_cols = [
        ("release_run_id", "VARCHAR(36)", "FK"),
        ("measurement_id", "INT", "PK"),
        ("person_id, val, ...", "snapshot"),
    ]
    t_gm_y = round(t_gc_y + t_gc_h + 28, 1)
    t_gm_h = erd_table_height(t_gm_cols, row_h=g_rh)

    t_gd_cols = [
        ("release_run_id", "VARCHAR(36)", "FK"),
        ("drug_exposure_id", "INT", "PK"),
        ("person_id, drug, ...", "snapshot"),
    ]
    t_gd_y = round(t_gm_y + t_gm_h + 28, 1)
    t_gd_h = erd_table_height(t_gd_cols, row_h=g_rh)

    # -----------------------------------------------------------------------
    # 3. Orthogonal Crow's Foot & ETL Connectors (routed strictly in gutters)
    # -----------------------------------------------------------------------
    # 3a. Bronze -> CDM logical ETL flow (Gutter 1-2: x=260..290)
    parts.append(
        draw_polyline_arrow(
            [(b_x + b_w, t_raw_y + 52), (275, t_raw_y + 52), (275, t_per_y + 52), (c_x, t_per_y + 52)],
            marker_end="arrow-solid",
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.6,
            label="ETL",
            label_pos=(275, t_raw_y + 32),
            label_size=9.4,
            label_weight="bold",
            corner_radius=4,
        )
    )
    # source_upload -> raw_source (audit metadata)
    b_mid = b_x + b_w / 2
    parts.append(
        draw_polyline_arrow(
            [(b_mid, t_up_y), (b_mid, t_raw_y + t_raw_h)],
            marker_end="arrow-open",
            dashed=True,
            stroke=GRAY,
            stroke_width=1.35,
            label="ghi nhận",
            label_pos=(b_mid + 34, t_raw_y + t_raw_h + 18),
            label_size=9.2,
            corner_radius=0,
        )
    )

    # 3b. OMOP CDM: cdm.person (1) -> condition_occurrence, measurement, drug_exposure (0..*)
    cdm_spine_x = 303.0
    per_fk_y = t_per_y + 50.0
    cond_fk_y = t_cond_y + 62.0
    meas_fk_y = t_meas_y + 62.0
    drug_fk_y = t_drug_y + 62.0
    parts.append(
        draw_polyline_arrow(
            [(c_x, per_fk_y), (cdm_spine_x, per_fk_y), (cdm_spine_x, drug_fk_y), (c_x, drug_fk_y)],
            marker_start="crow-one",
            marker_end="crow-zero-many",
            stroke=BLUE,
            stroke_width=1.6,
            corner_radius=4,
        )
    )
    for ty in (cond_fk_y, meas_fk_y):
        parts.append(
            draw_polyline_arrow(
                [(cdm_spine_x, ty), (c_x, ty)],
                marker_end="crow-zero-many",
                stroke=BLUE,
                stroke_width=1.6,
                corner_radius=0,
            )
        )

    # 3c. cdm.person (1) -> analytics.issue_detail (0..*) across Gutter 2-3 (x=621)
    parts.append(
        draw_polyline_arrow(
            [(c_x + c_w, t_per_y + 50), (621, t_per_y + 50), (621, t_iss_y + 82), (a1_x, t_iss_y + 82)],
            marker_start="crow-one",
            marker_end="crow-zero-many",
            dashed=True,
            stroke=BLUE,
            stroke_width=1.5,
            label="person_id",
            label_pos=(621, 266),
            label_size=9.0,
            corner_radius=5,
        )
    )

    # 3d. analytics.dq_run (1) -> child tables in Zone 3
    a1_mid = a1_x + a1_w / 2
    parts.append(
        draw_polyline_arrow(
            [(a1_mid, t_run_y + t_run_h), (a1_mid, t_iss_y)],
            marker_start="crow-one",
            marker_end="crow-zero-many",
            stroke=TEAL,
            stroke_width=1.6,
            corner_radius=0,
        )
    )

    # Inner gutter trunk x=925 between Sub-col 3A (x..906) and Sub-col 3B (x=944..)
    a_trunk_x = 925.0
    run_out_y = t_run_y + 50.0
    grp_in_y = t_grp_y + 50.0
    rs_in_y = t_rs_y + 50.0
    qm_in_y = t_qm_y + 50.0
    log_in_y = t_log_y + 116.0

    # dq_run -> issue_group (horizontal across gutter)
    parts.append(
        draw_polyline_arrow(
            [(a1_x + a1_w, run_out_y), (a2_x, grp_in_y)],
            marker_start="crow-one",
            marker_end="crow-zero-many",
            stroke=TEAL,
            stroke_width=1.6,
            corner_radius=0,
        )
    )
    # Trunk descending from (a_trunk_x, run_out_y) to quality_metric & rule_run_summary & event_log
    parts.append(
        draw_polyline_arrow(
            [(a_trunk_x, run_out_y), (a_trunk_x, qm_in_y), (a2_x, qm_in_y)],
            marker_end="crow-zero-many",
            stroke=TEAL,
            stroke_width=1.55,
            corner_radius=4,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(a_trunk_x, rs_in_y), (a2_x, rs_in_y)],
            marker_end="crow-zero-many",
            stroke=TEAL,
            stroke_width=1.55,
            corner_radius=0,
        )
    )
    # Optional FK: dq_run (0..1) -> event_log (0..*): continues down a_trunk_x to log_in_y
    parts.append(
        draw_polyline_arrow(
            [(a_trunk_x, qm_in_y), (a_trunk_x, log_in_y), (a1_x + a1_w, log_in_y)],
            marker_end="crow-zero-many",
            dashed=True,
            stroke=GRAY,
            stroke_width=1.45,
            corner_radius=4,
        )
    )

    # issue_group (1) -> cdm_proposal (0..1) vertical
    a2_mid = a2_x + a2_w / 2
    parts.append(
        draw_polyline_arrow(
            [(a2_mid, t_grp_y + t_grp_h), (a2_mid, t_prop_y)],
            marker_start="crow-one",
            marker_end="crow-zero-one",
            stroke=TEAL,
            stroke_width=1.6,
            corner_radius=0,
        )
    )

    # 3e. analytics.dq_run (1) -> gold.omop_release (0..1) routed cleanly along top corridor y=108
    parts.append(
        draw_polyline_arrow(
            [
                (a1_x + a1_w - 30, t_run_y),
                (a1_x + a1_w - 30, 108),
                (1222, 108),
                (1222, t_rel_y + 50),
                (g_x, t_rel_y + 50),
            ],
            marker_start="crow-one",
            marker_end="crow-zero-one",
            stroke=GREEN,
            stroke_width=1.65,
            label="Gold Gate",
            label_pos=(1068, 108),
            label_size=9.5,
            label_weight="bold",
            corner_radius=5,
        )
    )

    # 3f. gold.omop_release (1) -> 4 gold.omop_* snapshot tables (0..*) via left spine x=1248
    g_spine_x = 1248.0
    rel_out_y = t_rel_y + t_rel_h - 18.0
    gp_in_y = t_gp_y + 46.0
    gc_in_y = t_gc_y + 46.0
    gm_in_y = t_gm_y + 46.0
    gd_in_y = t_gd_y + 46.0
    parts.append(
        draw_polyline_arrow(
            [(g_x, rel_out_y), (g_spine_x, rel_out_y), (g_spine_x, gd_in_y), (g_x, gd_in_y)],
            marker_start="crow-one",
            marker_end="crow-zero-many",
            stroke=GREEN,
            stroke_width=1.6,
            corner_radius=4,
        )
    )
    for gy in (gp_in_y, gc_in_y, gm_in_y):
        parts.append(
            draw_polyline_arrow(
                [(g_spine_x, gy), (g_x, gy)],
                marker_end="crow-zero-many",
                stroke=GREEN,
                stroke_width=1.6,
                corner_radius=0,
            )
        )

    # -----------------------------------------------------------------------
    # 4. Draw ERD Tables on Top
    # -----------------------------------------------------------------------
    # Zone 1: Bronze
    parts.append(draw_erd_table(b_x, t_raw_y, b_w, "bronze.raw_source", t_raw_cols, schema_color=GRAY, row_h=b_rh))
    parts.append(draw_erd_table(b_x, t_up_y, b_w, "analytics.source_upload", t_up_cols, schema_color=ORANGE, row_h=b_rh))
    parts.append(draw_erd_table(b_x, t_demo_y, b_w, "analytics.bronze_demo_load", t_demo_cols, schema_color=ORANGE, row_h=b_rh))
    parts.append(
        draw_box(
            b_x, dqcfg_y, b_w, dqcfg_h,
            title="Schema phụ trợ: dq_config.*",
            subtitle_lines=[
                "• measurement_definition",
                "  (danh mục chỉ số IQR/PSI/IF)",
                "• measurement_unit_map",
                "  (quy đổi đơn vị chuẩn hóa)",
                "• 33 luật SQL: rule_catalog.csv",
            ],
            fill=WHITE,
            stroke=GRAY,
            header_fill=GRAY,
            rx=6,
            shadow=False,
            title_size=10.6,
            subtitle_size=9.5,
            subtitle_align="start",
        )
    )

    # Zone 2: OMOP CDM
    parts.append(draw_erd_table(c_x, t_per_y, c_w, "cdm.person", t_per_cols, schema_color=BLUE, row_h=c_rh))
    parts.append(draw_erd_table(c_x, t_cond_y, c_w, "cdm.condition_occurrence", t_cond_cols, schema_color=BLUE, row_h=c_rh))
    parts.append(draw_erd_table(c_x, t_meas_y, c_w, "cdm.measurement", t_meas_cols, schema_color=BLUE, row_h=c_rh))
    parts.append(draw_erd_table(c_x, t_drug_y, c_w, "cdm.drug_exposure", t_drug_cols, schema_color=BLUE, row_h=c_rh))

    # Zone 3: Analytics
    parts.append(draw_erd_table(a1_x, t_run_y, a1_w, "analytics.dq_run", t_run_cols, schema_color=NAVY, row_h=a_rh))
    parts.append(draw_erd_table(a1_x, t_iss_y, a1_w, "analytics.issue_detail", t_iss_cols, schema_color=TEAL, row_h=a_rh))
    parts.append(draw_erd_table(a1_x, t_harm_y, a1_w, "analytics.harmonization_run", t_harm_cols, schema_color=TEAL, row_h=a_rh))
    parts.append(draw_erd_table(a1_x, t_log_y, a1_w, "analytics.event_log", t_log_cols, schema_color=TEAL, row_h=a_rh))

    parts.append(draw_erd_table(a2_x, t_grp_y, a2_w, "analytics.issue_group", t_grp_cols, schema_color=TEAL, row_h=a_rh))
    parts.append(draw_erd_table(a2_x, t_prop_y, a2_w, "analytics.cdm_proposal", t_prop_cols, schema_color=TEAL, row_h=a_rh))
    parts.append(draw_erd_table(a2_x, t_rs_y, a2_w, "analytics.rule_run_summary", t_rs_cols, schema_color=TEAL, row_h=a_rh))
    parts.append(draw_erd_table(a2_x, t_qm_y, a2_w, "analytics.quality_metric", t_qm_cols, schema_color=TEAL, row_h=a_rh))
    parts.append(draw_erd_table(a2_x, t_ov_y, a2_w, "analytics.rule_override", t_ov_cols, schema_color=TEAL, row_h=a_rh))

    # Zone 4: Gold
    parts.append(draw_erd_table(g_x, t_rel_y, g_w, "gold.omop_release", t_rel_cols, schema_color=GREEN, row_h=g_rh))
    parts.append(draw_erd_table(g_x, t_gp_y, g_w, "gold.omop_person", t_gp_cols, schema_color=GREEN, row_h=g_rh))
    parts.append(draw_erd_table(g_x, t_gc_y, g_w, "gold.omop_condition_occurrence", t_gc_cols, schema_color=GREEN, row_h=g_rh))
    parts.append(draw_erd_table(g_x, t_gm_y, g_w, "gold.omop_measurement", t_gm_cols, schema_color=GREEN, row_h=g_rh))
    parts.append(draw_erd_table(g_x, t_gd_y, g_w, "gold.omop_drug_exposure", t_gd_cols, schema_color=GREEN, row_h=g_rh))

    # Compact Gold snapshot note inside Zone 4 bottom
    parts.append(
        draw_box(
            g_x, round(t_gd_y + t_gd_h + 26, 1), g_w, 84,
            title="Bản chụp Gold bất biến",
            subtitle_lines=[
                "Chỉ phát hành bệnh nhân sạch",
                "(không còn lỗi mức REVIEW/HIGH)",
                "khi tỷ lệ đạt >= ngưỡng cấu hình.",
            ],
            fill=WHITE,
            stroke=GREEN,
            rx=6,
            shadow=False,
            title_size=10.5,
            subtitle_size=9.5,
        )
    )

    # -----------------------------------------------------------------------
    # 5. Bottom Legend Bar
    # -----------------------------------------------------------------------
    parts.append(_draw_legend(974))

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Entity-Relationship Diagram 06 - Lược đồ Dữ liệu Medallion (PostgreSQL 16)",
        subtitle="Bronze -> OMOP CDM 5.4 (Silver) -> Analytics & Governance -> Gold Release",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    OUT_SVG.write_text(build_svg(), encoding="utf-8")
    print(f"Generated {OUT_SVG} ({WIDTH}x{HEIGHT})")


if __name__ == "__main__":
    main()
