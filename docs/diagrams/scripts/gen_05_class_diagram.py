"""Generate Diagram 05: UML 2.5 Class Diagram (`docs/diagrams/svg/05_class_diagram.svg`)."""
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
    MONO_FAMILY,
    NAVY,
    ORANGE,
    ORANGE_TINT,
    SUBTEXT,
    TEAL,
    TEAL_TINT,
    TEXT,
    WHITE,
    class_box_height,
    draw_class_box,
    draw_pill_label,
    draw_polyline_arrow,
    draw_text_multiline,
    estimate_text_width,
    svg_doc,
)

ROOT = SCRIPT_DIR.parents[2]
OUT_SVG = ROOT / "docs" / "diagrams" / "svg" / "05_class_diagram.svg"

WIDTH = 1480
HEIGHT = 960


def _draw_package(
    x: float,
    y: float,
    w: float,
    h: float,
    name: str,
    fill: str,
    stroke: str,
    tab_h: float = 24.0,
) -> str:
    """Render a UML 2.5 Package container with top-left folder tab."""
    tab_w = max(130.0, round(estimate_text_width(name, size=11.0, bold=True) + 28.0, 2))
    body_y = y + tab_h
    body_h = h - tab_h
    return "\n".join(
        [
            f'<rect x="{x}" y="{y}" width="{tab_w}" height="{tab_h + 4}" rx="4" '
            f'fill="{stroke}" stroke="{stroke}" stroke-width="1.4"/>',
            f'<rect x="{x}" y="{body_y}" width="{w}" height="{body_h}" rx="6" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5" stroke-dasharray="7,4"/>',
            draw_text_multiline(
                x + 12,
                y + 16,
                [name],
                size=10.8,
                weight="bold",
                fill=WHITE,
                anchor="start",
                font_family=MONO_FAMILY,
            ),
        ]
    )


def _mult_label(x: float, y: float, text: str, fill: str = NAVY) -> str:
    """Render a crisp UML multiplicity label backed by a small opaque pill."""
    return draw_pill_label(
        x,
        y,
        [text],
        size=9.8,
        fill=fill,
        bg=WHITE,
        weight="bold",
        pad_x=3.5,
        pad_y=1.2,
    )


def _draw_legend(y: float) -> str:
    """Render a compact UML 2.5 relationship legend bar at the bottom."""
    bx, bw, bh = 18.0, WIDTH - 36.0, 38.0
    parts = [
        f'<rect x="{bx}" y="{y}" width="{bw}" height="{bh}" rx="6" '
        f'fill="{LIGHT_BG}" stroke="{BORDER}" stroke-width="1.2"/>',
        draw_text_multiline(
            bx + 14, y + 23, ["Chú giải UML 2.5:"], size=10.8, weight="bold", fill=NAVY, anchor="start"
        ),
    ]
    cy = y + 19.0
    items = [
        (160, 215, "comp-diamond", None, False, BLUE, "Composition (sở hữu)"),
        (378, 433, "aggr-diamond", "arrow-open", False, TEAL, "Aggregation (tiêm phụ thuộc)"),
        (642, 697, None, "arrow-inherit", True, ORANGE, "Realization (triển khai Protocol)"),
        (930, 985, None, "arrow-open", True, GRAY, "Dependency («use» / «create» / «call»)"),
    ]
    for x1, x2, m_start, m_end, dashed, col, label in items:
        parts.append(
            draw_polyline_arrow(
                [(x1, cy), (x2, cy)],
                marker_start=m_start,
                marker_end=m_end,
                dashed=dashed,
                stroke=col,
                stroke_width=1.6,
                corner_radius=0,
            )
        )
        parts.append(
            draw_text_multiline(
                x2 + 10, y + 23, [label], size=10.4, fill=TEXT, anchor="start"
            )
        )
    return "\n".join(parts)


def build_svg() -> str:
    parts: list[str] = []

    # -----------------------------------------------------------------------
    # 1. Package Zones (subtle backgrounds, drawn first)
    # -----------------------------------------------------------------------
    # Left: agent.harmonizer.models
    parts.append(_draw_package(18, 60, 448, 836, "agent.harmonizer.models", BLUE_TINT, BLUE))
    # Center-Top: agent.harmonizer
    parts.append(_draw_package(514, 60, 456, 486, "agent.harmonizer", TEAL_TINT, TEAL))
    # Center-Bottom: hf_omop_demo
    parts.append(_draw_package(514, 558, 456, 338, "hf_omop_demo", GREEN_TINT, GREEN))
    # Right: agent.harmonizer.backends
    parts.append(_draw_package(1018, 60, 444, 836, "agent.harmonizer.backends", ORANGE_TINT, ORANGE))

    # -----------------------------------------------------------------------
    # 2. Package: agent.harmonizer.models (Pydantic BaseModels)
    # -----------------------------------------------------------------------
    tp_x, tp_y, tp_w = 34, 96, 416
    tp_attrs = [
        "+source_name: str",
        "+row_count: int",
        "+sample_size: int",
        "+columns: list[ColumnProfile]",
        "+pairwise_hints: dict[str, Any]",
    ]
    tp_meths = ["+to_compact_state_text() -> str"]
    tp_h = class_box_height(tp_attrs, tp_meths, stereotype="BaseModel", row_h=16.5)

    cp_x, cp_y, cp_w = 34, round(tp_y + tp_h + 34, 1), 416
    cp_attrs = [
        "+name: str",
        "+inferred_dtype: Literal[...]",
        "+null_rate: float",
        "+unique_count: int",
        "+numeric_stats: dict | None",
        "+sample_values: list[str]",
    ]
    cp_meths: list[str] = []
    cp_h = class_box_height(cp_attrs, cp_meths, stereotype="BaseModel", row_h=16.5)

    ms_x, ms_y, ms_w = 34, round(cp_y + cp_h + 32, 1), 416
    ms_attrs = [
        "+source_table: str",
        "+source_name: str",
        "+mappings: list[ColumnMapping]",
        "+metrics: HarmonizationMetrics",
    ]
    ms_meths: list[str] = []
    ms_h = class_box_height(ms_attrs, ms_meths, stereotype="BaseModel", row_h=16.5)

    cm_y = round(ms_y + ms_h + 44, 1)
    cm_x, cm_w = 30, 208
    cm_attrs = [
        "+source_column: str",
        "+semantic_slot: str",
        "+target_table: str",
        "+confidence: float",
        "+margin: float",
        "+decided_by: Literal",
        "+needs_review: bool",
    ]
    cm_h = class_box_height(cm_attrs, [], stereotype="BaseModel", row_h=16.0)

    hm_x, hm_w = 248, 208
    hm_attrs = [
        "+mode: str",
        "+system1_backend: str",
        "+system1_resolved: int",
        "+escalated_to_llm: int",
        "+latency_ms: float",
        "+input_tokens: int",
        "+output_tokens: int",
    ]
    hm_h = class_box_height(hm_attrs, [], stereotype="BaseModel", row_h=16.0)

    # -----------------------------------------------------------------------
    # 3. Package: agent.harmonizer (Orchestrator & Core Modules)
    # -----------------------------------------------------------------------
    orch_x, orch_y, orch_w = 532, 96, 420
    orch_attrs = [
        "-decision_backend: DecisionBackend",
        "-llm_backend: LLMBackend | None",
        "-conf_threshold: float = 0.80",
        "-margin_threshold: float = 0.20",
    ]
    orch_meths = [
        "+propose_mapping(profile, mode) -> MappingSpec",
        "+create_orchestrator_from_env() -> Orchestrator",
    ]
    orch_h = class_box_height(orch_attrs, orch_meths, stereotype="service", row_h=16.0)

    prof_x, prof_y, prof_w = 532, round(orch_y + orch_h + 36, 1), 200
    prof_meths = [
        "+profile_dataframe(df)",
        "+profile_bronze_table()",
    ]
    prof_h = class_box_height([], prof_meths, stereotype="module: profiler", row_h=16.0)

    solv_x, solv_y, solv_w = 752, prof_y, 200
    solv_meths = [
        "+solve_table_assignment()",
        "-_apply_pairwise_checks()",
    ]
    solv_h = class_box_height([], solv_meths, stereotype="module: solver", row_h=16.0)

    comp_x, comp_y, comp_w = 532, round(prof_y + prof_h + 26, 1), 420
    comp_meths = [
        "+validate_mapping_spec(spec, cols) -> list[str]",
        "+compile_bronze_to_cdm_sql(spec, cols) -> str",
        "+dry_run_preview(engine, spec) -> dict",
    ]
    comp_h = class_box_height([], comp_meths, stereotype="module: sql_compiler", row_h=16.0)

    # -----------------------------------------------------------------------
    # 4. Package: hf_omop_demo (Settings & Pipeline Services)
    # -----------------------------------------------------------------------
    set_x, set_y, set_w = 530, 594, 202
    set_attrs = [
        "+reference_start: date",
        "+current_start: date",
        "+iqr_multiplier: float",
        "+psi_warning: float",
        "+psi_high: float",
        "+if_contamination: float",
    ]
    set_meths = ["+from_env() -> DQSettings"]
    set_h = class_box_height(set_attrs, set_meths, stereotype="dataclass", row_h=15.0)

    gold_x, gold_y, gold_w = 530, round(set_y + set_h + 18, 1), 202
    gold_meths = [
        "+assess(conn, threshold)",
        "+publish(engine, run_id)",
    ]
    gold_h = class_box_height([], gold_meths, stereotype="service: gold", row_h=15.5)

    pipe_x, pipe_y, pipe_w = 758, 594, 198
    pipe_meths = [
        "+run_pipeline(engine)",
        "+measure_demo_silver()",
    ]
    pipe_h = class_box_height([], pipe_meths, stereotype="service: pipeline", row_h=16.0)

    ui_x, ui_y, ui_w = 758, round(pipe_y + pipe_h + 30, 1), 198
    ui_meths = [
        "+get_pipeline_overview()",
        "+start_dq_check_async()",
        "+set_rule_enabled(id)",
        "+log_event(engine, msg)",
    ]
    ui_h = class_box_height([], ui_meths, stereotype="service: ui_backend", row_h=16.0)

    # -----------------------------------------------------------------------
    # 5. Package: agent.harmonizer.backends (Protocols & Implementations)
    # -----------------------------------------------------------------------
    db_x, db_y, db_w = 1034, 96, 412
    db_attrs = ["+name: str"]
    db_meths = ["+score_table(profile, questions) -> DecisionResult"]
    db_h = class_box_height(db_attrs, db_meths, stereotype="interface", row_h=15.5)

    impl_x, impl_w = 1072, 374
    heur_y = round(db_y + db_h + 24, 1)
    heur_attrs = ['+name: str = "heuristic"']
    heur_meths = ["+score_table(profile, questions) -> DecisionResult"]
    heur_h = class_box_height(heur_attrs, heur_meths, row_h=15.0)

    jev_y = round(heur_y + heur_h + 14, 1)
    jev_attrs = ["+api_url: str", '+model: str = "d1.2"']
    jev_meths = ["+score_table(profile, questions) -> DecisionResult"]
    jev_h = class_box_height(jev_attrs, jev_meths, row_h=15.0)

    kag_y = round(jev_y + jev_h + 14, 1)
    kag_attrs = ["+base_url: str", '+model: str = "LiquidAI/d1-2B"']
    kag_meths = ["+score_table(profile, questions) -> DecisionResult"]
    kag_h = class_box_height(kag_attrs, kag_meths, row_h=15.0)

    llm_x, llm_y, llm_w = 1034, round(kag_y + kag_h + 34, 1), 412
    llm_attrs = ["+name: str"]
    llm_meths = ["+map_columns(profile, cols, drafts) -> LLMResult"]
    llm_h = class_box_height(llm_attrs, llm_meths, stereotype="interface", row_h=15.5)

    gai_y = round(llm_y + llm_h + 24, 1)
    gai_attrs = ["+api_key: str", '+model: str = "gemini-3.5-flash-lite"']
    gai_meths = ["+map_columns(profile, cols, drafts) -> LLMResult"]
    gai_h = class_box_height(gai_attrs, gai_meths, row_h=15.0)

    oai_y = round(gai_y + gai_h + 14, 1)
    oai_attrs = ["+base_url: str", "+model: str"]
    oai_meths = ["+map_columns(profile, cols, drafts) -> LLMResult"]
    oai_h = class_box_height(oai_attrs, oai_meths, row_h=15.0)

    # -----------------------------------------------------------------------
    # 6. Connectors (drawn before class boxes or cleanly to edges)
    # -----------------------------------------------------------------------
    # 6a. Compositions inside agent.harmonizer.models
    tp_mid = tp_x + tp_w / 2
    parts.append(
        draw_polyline_arrow(
            [(tp_mid, tp_y + tp_h), (tp_mid, cp_y)],
            marker_start="comp-diamond",
            marker_end=None,
            stroke=BLUE,
            stroke_width=1.6,
            corner_radius=0,
        )
    )
    parts.append(_mult_label(tp_mid - 16, tp_y + tp_h + 11, "1", BLUE))
    parts.append(_mult_label(tp_mid + 20, cp_y - 10, "1..*", BLUE))

    cm_mid = cm_x + cm_w / 2
    hm_mid = hm_x + hm_w / 2
    parts.append(
        draw_polyline_arrow(
            [(cm_mid, ms_y + ms_h), (cm_mid, cm_y)],
            marker_start="comp-diamond",
            marker_end=None,
            stroke=BLUE,
            stroke_width=1.6,
            corner_radius=0,
        )
    )
    parts.append(_mult_label(cm_mid - 16, ms_y + ms_h + 13, "1", BLUE))
    parts.append(_mult_label(cm_mid + 20, cm_y - 11, "1..*", BLUE))

    parts.append(
        draw_polyline_arrow(
            [(hm_mid, ms_y + ms_h), (hm_mid, cm_y)],
            marker_start="comp-diamond",
            marker_end=None,
            stroke=BLUE,
            stroke_width=1.6,
            corner_radius=0,
        )
    )
    parts.append(_mult_label(hm_mid - 16, ms_y + ms_h + 13, "1", BLUE))
    parts.append(_mult_label(hm_mid + 16, cm_y - 11, "1", BLUE))

    # 6b. Realizations inside agent.harmonizer.backends (left vertical bus x=1048)
    bus_x = 1048.0
    dec_join_y = db_y + db_h + 13.0
    parts.append(
        draw_polyline_arrow(
            [(impl_x, heur_y + heur_h / 2), (bus_x, heur_y + heur_h / 2), (bus_x, dec_join_y), (1112, dec_join_y), (1112, db_y + db_h)],
            marker_end="arrow-inherit",
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.55,
            corner_radius=4,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(impl_x, jev_y + jev_h / 2), (bus_x, jev_y + jev_h / 2), (bus_x, heur_y + heur_h / 2)],
            marker_end=None,
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.55,
            corner_radius=4,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(impl_x, kag_y + kag_h / 2), (bus_x, kag_y + kag_h / 2), (bus_x, jev_y + jev_h / 2)],
            marker_end=None,
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.55,
            corner_radius=4,
        )
    )

    llm_join_y = llm_y + llm_h + 13.0
    parts.append(
        draw_polyline_arrow(
            [(impl_x, gai_y + gai_h / 2), (bus_x, gai_y + gai_h / 2), (bus_x, llm_join_y), (1112, llm_join_y), (1112, llm_y + llm_h)],
            marker_end="arrow-inherit",
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.55,
            corner_radius=4,
        )
    )
    parts.append(
        draw_polyline_arrow(
            [(impl_x, oai_y + oai_h / 2), (bus_x, oai_y + oai_h / 2), (bus_x, gai_y + gai_h / 2)],
            marker_end=None,
            dashed=True,
            stroke=ORANGE,
            stroke_width=1.55,
            corner_radius=4,
        )
    )

    # 6c. Aggregations: HarmonizationOrchestrator -> DecisionBackend & LLMBackend (Gutter 2)
    parts.append(
        draw_polyline_arrow(
            [(orch_x + orch_w, 144), (db_x, 144)],
            marker_start="aggr-diamond",
            marker_end="arrow-open",
            stroke=TEAL,
            stroke_width=1.6,
            corner_radius=0,
        )
    )
    parts.append(_mult_label(orch_x + orch_w + 11, 130, "1", TEAL))
    parts.append(_mult_label(db_x - 10, 130, "1", TEAL))

    g2_x = 994.0
    parts.append(
        draw_polyline_arrow(
            [(orch_x + orch_w, 198), (g2_x, 198), (g2_x, llm_y + llm_h / 2), (llm_x, llm_y + llm_h / 2)],
            marker_start="aggr-diamond",
            marker_end="arrow-open",
            stroke=TEAL,
            stroke_width=1.6,
            corner_radius=5,
        )
    )
    parts.append(_mult_label(orch_x + orch_w + 11, 184, "1", TEAL))
    parts.append(_mult_label(llm_x - 17, llm_y + llm_h / 2 - 14, "0..1", TEAL))

    # 6d. Dependencies across Gutter 1 (zero crossings!)
    # Orchestrator -> TableProfile («use»)
    parts.append(
        draw_polyline_arrow(
            [(orch_x, 152), (tp_x + tp_w, 152)],
            marker_end="arrow-open",
            dashed=True,
            stroke=GRAY,
            stroke_width=1.45,
            label="«use»",
            label_pos=(491, 138),
            label_size=9.5,
            label_italic=True,
            corner_radius=0,
        )
    )
    # TableProfiler -> TableProfile («create»)
    parts.append(
        draw_polyline_arrow(
            [(prof_x, prof_y + 34), (490, prof_y + 34), (490, tp_y + tp_h - 32), (tp_x + tp_w, tp_y + tp_h - 32)],
            marker_end="arrow-open",
            dashed=True,
            stroke=TEAL,
            stroke_width=1.45,
            label="«create»",
            label_pos=(490, 276),
            label_size=9.4,
            label_italic=True,
            corner_radius=5,
        )
    )
    # Orchestrator -> MappingSpec («create», routes down gap x=742 between Profiler & Solver, then Gutter 1 x=484 -> top of MappingSpec)
    gap_mid_x = 742.0
    corridor_y = round(prof_y + prof_h + 13, 1)
    parts.append(
        draw_polyline_arrow(
            [
                (gap_mid_x, orch_y + orch_h),
                (gap_mid_x, corridor_y),
                (482, corridor_y),
                (482, ms_y + 26),
                (ms_x + ms_w, ms_y + 26),
            ],
            marker_end="arrow-open",
            dashed=True,
            stroke=NAVY,
            stroke_width=1.45,
            label="«create»",
            label_pos=(612, corridor_y),
            label_size=9.4,
            label_italic=True,
            corner_radius=5,
        )
    )
    # SQLCompiler -> MappingSpec («use», routes below y=ms_y+26 via x=500 -> y=ms_y+72, zero crossing!)
    parts.append(
        draw_polyline_arrow(
            [
                (comp_x, comp_y + comp_h - 20),
                (500, comp_y + comp_h - 20),
                (500, ms_y + 72),
                (ms_x + ms_w, ms_y + 72),
            ],
            marker_end="arrow-open",
            dashed=True,
            stroke=GRAY,
            stroke_width=1.45,
            label="«use»",
            label_pos=(492, ms_y + 92),
            label_size=9.4,
            label_italic=True,
            corner_radius=5,
        )
    )

    # 6e. Internal dependencies inside agent.harmonizer
    solv_mid = solv_x + solv_w / 2
    parts.append(
        draw_polyline_arrow(
            [(solv_mid, orch_y + orch_h), (solv_mid, solv_y)],
            marker_end="arrow-open",
            dashed=True,
            stroke=TEAL,
            stroke_width=1.45,
            label="«call»",
            label_pos=(solv_mid + 30, orch_y + orch_h + 18),
            label_size=9.4,
            label_italic=True,
            corner_radius=0,
        )
    )

    # 6f. Internal dependencies inside hf_omop_demo
    # PipelineRunner -> DQSettings
    parts.append(
        draw_polyline_arrow(
            [(pipe_x, pipe_y + pipe_h / 2), (set_x + set_w, pipe_y + pipe_h / 2)],
            marker_end="arrow-open",
            dashed=True,
            stroke=GREEN,
            stroke_width=1.45,
            corner_radius=0,
        )
    )
    # UIBackendService -> PipelineRunner
    pipe_mid = pipe_x + pipe_w / 2
    parts.append(
        draw_polyline_arrow(
            [(pipe_mid, ui_y), (pipe_mid, pipe_y + pipe_h)],
            marker_end="arrow-open",
            dashed=True,
            stroke=GREEN,
            stroke_width=1.45,
            label="«async»",
            label_pos=(pipe_mid + 34, pipe_y + pipe_h + 15),
            label_size=9.2,
            label_italic=True,
            corner_radius=0,
        )
    )
    # UIBackendService -> GoldService
    parts.append(
        draw_polyline_arrow(
            [(ui_x, ui_y + ui_h - 32), (744, ui_y + ui_h - 32), (744, gold_y + gold_h / 2), (gold_x + gold_w, gold_y + gold_h / 2)],
            marker_end="arrow-open",
            dashed=True,
            stroke=GREEN,
            stroke_width=1.45,
            corner_radius=4,
        )
    )

    # -----------------------------------------------------------------------
    # 7. Class Boxes (drawn on top of connectors for crisp borders)
    # -----------------------------------------------------------------------
    # Package 1: models
    parts.append(draw_class_box(tp_x, tp_y, tp_w, "TableProfile", tp_attrs, tp_meths, stereotype="BaseModel", stroke=BLUE, header_fill=BLUE, row_h=16.5))
    parts.append(draw_class_box(cp_x, cp_y, cp_w, "ColumnProfile", cp_attrs, cp_meths, stereotype="BaseModel", stroke=BLUE, header_fill=BLUE, row_h=16.5))
    parts.append(draw_class_box(ms_x, ms_y, ms_w, "MappingSpec", ms_attrs, ms_meths, stereotype="BaseModel", stroke=NAVY, header_fill=NAVY, row_h=16.5))
    parts.append(draw_class_box(cm_x, cm_y, cm_w, "ColumnMapping", cm_attrs, [], stereotype="BaseModel", stroke=BLUE, header_fill=BLUE, row_h=16.0))
    parts.append(draw_class_box(hm_x, cm_y, hm_w, "HarmonizationMetrics", hm_attrs, [], stereotype="BaseModel", stroke=BLUE, header_fill=BLUE, row_h=16.0))

    # Package 2A: agent.harmonizer
    parts.append(draw_class_box(orch_x, orch_y, orch_w, "HarmonizationOrchestrator", orch_attrs, orch_meths, stereotype="service", stroke=TEAL, header_fill=TEAL, row_h=16.0))
    parts.append(draw_class_box(prof_x, prof_y, prof_w, "TableProfiler", [], prof_meths, stereotype="module: profiler", stroke=TEAL, header_fill=NAVY, row_h=16.0))
    parts.append(draw_class_box(solv_x, solv_y, solv_w, "ConstraintSolver", [], solv_meths, stereotype="module: solver", stroke=TEAL, header_fill=NAVY, row_h=16.0))
    parts.append(draw_class_box(comp_x, comp_y, comp_w, "SQLCompiler", [], comp_meths, stereotype="module: sql_compiler", stroke=TEAL, header_fill=NAVY, row_h=16.0))

    # Package 2B: hf_omop_demo
    parts.append(draw_class_box(set_x, set_y, set_w, "DQSettings", set_attrs, set_meths, stereotype="dataclass", stroke=GREEN, header_fill=GREEN, row_h=15.0))
    parts.append(draw_class_box(gold_x, gold_y, gold_w, "GoldService", [], gold_meths, stereotype="service: gold", stroke=GREEN, header_fill=NAVY, row_h=15.5))
    parts.append(draw_class_box(pipe_x, pipe_y, pipe_w, "PipelineRunner", [], pipe_meths, stereotype="service: pipeline", stroke=GREEN, header_fill=GREEN, row_h=16.0))
    parts.append(draw_class_box(ui_x, ui_y, ui_w, "UIBackendService", [], ui_meths, stereotype="service: ui_backend", stroke=GREEN, header_fill=GREEN, row_h=16.0))

    # Package 3: backends
    parts.append(draw_class_box(db_x, db_y, db_w, "DecisionBackend", db_attrs, db_meths, stereotype="interface", stroke=ORANGE, header_fill=ORANGE, row_h=15.5))
    parts.append(draw_class_box(impl_x, heur_y, impl_w, "HeuristicDecisionBackend", heur_attrs, heur_meths, stroke=ORANGE, header_fill=NAVY, row_h=15.0))
    parts.append(draw_class_box(impl_x, jev_y, impl_w, "JevDecisionBackend", jev_attrs, jev_meths, stroke=ORANGE, header_fill=NAVY, row_h=15.0))
    parts.append(draw_class_box(impl_x, kag_y, impl_w, "KaggleDecisionHTTPBackend", kag_attrs, kag_meths, stroke=ORANGE, header_fill=NAVY, row_h=15.0))

    parts.append(draw_class_box(llm_x, llm_y, llm_w, "LLMBackend", llm_attrs, llm_meths, stereotype="interface", stroke=ORANGE, header_fill=ORANGE, row_h=15.5))
    parts.append(draw_class_box(impl_x, gai_y, impl_w, "GoogleAIStudioLLMBackend", gai_attrs, gai_meths, stroke=ORANGE, header_fill=NAVY, row_h=15.0))
    parts.append(draw_class_box(impl_x, oai_y, impl_w, "OpenAICompatibleLLMBackend", oai_attrs, oai_meths, stroke=ORANGE, header_fill=NAVY, row_h=15.0))

    # -----------------------------------------------------------------------
    # 8. Bottom Legend Bar
    # -----------------------------------------------------------------------
    parts.append(_draw_legend(908))

    return svg_doc(
        WIDTH,
        HEIGHT,
        parts,
        title="Class Diagram 05 - Kiến trúc Hướng đối tượng Harmonizer & Pipeline Dịch vụ",
        subtitle="UML 2.5 · Pydantic Models, System-1/2 Backends, Solver & Services",
    )


def main() -> None:
    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    OUT_SVG.write_text(build_svg(), encoding="utf-8")
    print(f"Generated {OUT_SVG} ({WIDTH}x{HEIGHT})")


if __name__ == "__main__":
    main()
