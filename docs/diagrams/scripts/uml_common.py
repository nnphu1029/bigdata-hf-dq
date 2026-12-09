"""Common UML 2.5 & IEEE Vector SVG Engine for all architecture and design diagrams.

Vector PDF Rule:
    Any `<filter id="shadow">` wrapper MUST ONLY wrap unstroked background fill shapes
    (`<rect>`, `<ellipse>`, `<polygon>`). All borders, strokes, markers, icons, and
    `<text>` elements MUST remain outside `<g filter="url(#shadow)">` so `rsvg-convert -f pdf`
    preserves 100% crisp, selectable vector text and vector linework.
"""
from __future__ import annotations

import html
import math
from typing import Any, Sequence

# ---------------------------------------------------------------------------
# Official IEEE & Academic UML 2.5 Color Palette
# ---------------------------------------------------------------------------
NAVY = "#002855"
BLUE = "#00629B"
TEAL = "#007377"
GREEN = "#00843D"
ORANGE = "#D96B16"
RED = "#C62828"
GRAY = "#53565A"
LIGHT_BG = "#F7F9FC"
WHITE = "#FFFFFF"
BORDER = "#CBD5E1"
TEXT = "#0F172A"
SUBTEXT = "#475569"

# Subtle academic surface tints
NAVY_TINT = "#F1F5F9"
BLUE_TINT = "#EFF6FF"
TEAL_TINT = "#F0FDFA"
GREEN_TINT = "#F0FDF4"
ORANGE_TINT = "#FFF7ED"
RED_TINT = "#FEF2F2"

FONT_FAMILY = "'DejaVu Sans', 'Liberation Sans', sans-serif"
MONO_FAMILY = "'DejaVu Sans Mono', 'Liberation Mono', monospace"

_DARK_FILLS = frozenset({NAVY, BLUE, TEAL, GREEN, ORANGE, RED, GRAY, "#0F172A", "#1E293B"})

_NARROW_CHARS = frozenset("iljtfIr1.,:;!|()[]/'` ")
_WIDE_CHARS = frozenset("mwMWOQGDHNUAV@%«»+=<>~&")


def esc(s: Any) -> str:
    """Escape text safely for XML/SVG content and attributes."""
    return html.escape(str(s), quote=True)


def _norm_lines(lines: str | Sequence[str] | None) -> list[str]:
    """Normalize a string or sequence of strings into a list of lines."""
    if lines is None:
        return []
    if isinstance(lines, str):
        return [ln for ln in lines.splitlines()] if lines else []
    return [str(ln) for ln in lines]


def _fmt_stereotype(stereotype: str) -> str:
    """Wrap stereotype in guillemets «...» if non-empty and not already wrapped."""
    st = stereotype.strip()
    if not st:
        return ""
    if st.startswith("«") and st.endswith("»"):
        return st
    if st.startswith("<<") and st.endswith(">>"):
        return f"«{st[2:-2].strip()}»"
    return f"«{st}»"


def estimate_text_width(text: str, size: float = 12.0, bold: bool = False) -> float:
    """Estimate pixel width of UTF-8 Vietnamese/ASCII text in DejaVu Sans."""
    if not text:
        return 0.0
    units = 0.0
    for ch in text:
        if ch in _NARROW_CHARS:
            units += 0.36
        elif ch in _WIDE_CHARS:
            units += 0.80
        elif ch.isupper():
            units += 0.69
        else:
            units += 0.62
    factor = 1.07 if bold else 1.0
    return units * size * factor


def ellipse_boundary_point(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    target_x: float,
    target_y: float,
    pad: float = 0.0,
) -> tuple[float, float]:
    """Compute exact intersection point on an ellipse perimeter toward (target_x, target_y)."""
    dx = target_x - cx
    dy = target_y - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return (cx + rx + pad, cy)
    erx = max(1.0, rx + pad)
    ery = max(1.0, ry + pad)
    denom = math.hypot(dx / erx, dy / ery)
    t = 1.0 / denom
    return (round(cx + dx * t, 2), round(cy + dy * t, 2))


def defs_markers() -> str:
    """Return `<defs>` block with shadow filter and UML 2.5 / Crow's Foot markers."""
    return f"""  <defs>
    <!-- Soft drop shadow ONLY applied to unstroked background fills -->
    <filter id="shadow" x="-10%" y="-10%" width="124%" height="128%">
      <feGaussianBlur in="SourceAlpha" stdDeviation="2.2" result="blur"/>
      <feOffset in="blur" dx="0" dy="1.8" result="offsetBlur"/>
      <feComponentTransfer in="offsetBlur" result="fadedBlur">
        <feFuncA type="linear" slope="0.10"/>
      </feComponentTransfer>
      <feMerge>
        <feMergeNode in="fadedBlur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>

    <!-- Solid filled arrowhead (synchronous message / control flow / directed association) -->
    <marker id="arrow-solid" viewBox="0 0 10 10" refX="9" refY="5"
            markerWidth="7.5" markerHeight="7.5" orient="auto-start-reverse">
      <path d="M 0.5 1.4 L 9 5 L 0.5 8.6 z" fill="context-stroke"/>
    </marker>

    <!-- Open V arrowhead (dependency / include / extend / async / return message) -->
    <marker id="arrow-open" viewBox="0 0 10 10" refX="9" refY="5"
            markerWidth="8" markerHeight="8" orient="auto-start-reverse">
      <path d="M 1.2 1.4 L 9 5 L 1.2 8.6" fill="none" stroke="context-stroke"
            stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
    </marker>

    <!-- Hollow triangle arrowhead (UML generalization / realization) -->
    <marker id="arrow-inherit" viewBox="0 0 12 11" refX="10.5" refY="5.5"
            markerWidth="9.5" markerHeight="9" orient="auto-start-reverse">
      <polygon points="1,1.2 10.5,5.5 1,9.8" fill="{WHITE}" stroke="context-stroke"
               stroke-width="1.5" stroke-linejoin="round"/>
    </marker>

    <!-- Filled diamond (UML composition) -->
    <marker id="comp-diamond" viewBox="0 0 14 10" refX="13" refY="5"
            markerWidth="10.5" markerHeight="8" orient="auto-start-reverse">
      <polygon points="1,5 7,1.3 13,5 7,8.7" fill="context-stroke" stroke="context-stroke"
               stroke-width="1.2" stroke-linejoin="round"/>
    </marker>

    <!-- Hollow diamond (UML aggregation) -->
    <marker id="aggr-diamond" viewBox="0 0 14 10" refX="13" refY="5"
            markerWidth="10.5" markerHeight="8" orient="auto-start-reverse">
      <polygon points="1,5 7,1.3 13,5 7,8.7" fill="{WHITE}" stroke="context-stroke"
               stroke-width="1.4" stroke-linejoin="round"/>
    </marker>

    <!-- ERD Crow's Foot: Mandatory One (1..1) -->
    <marker id="crow-one" viewBox="0 0 16 12" refX="15" refY="6"
            markerWidth="11" markerHeight="9" orient="auto-start-reverse">
      <path d="M 0 6 L 15 6 M 11.5 1.8 L 11.5 10.2 M 7.5 1.8 L 7.5 10.2"
            fill="none" stroke="context-stroke" stroke-width="1.5" stroke-linecap="round"/>
    </marker>

    <!-- ERD Crow's Foot: Optional One (0..1) -->
    <marker id="crow-zero-one" viewBox="0 0 18 12" refX="17" refY="6"
            markerWidth="12.5" markerHeight="9" orient="auto-start-reverse">
      <path d="M 8 6 L 17 6 M 13 1.8 L 13 10.2"
            fill="none" stroke="context-stroke" stroke-width="1.5" stroke-linecap="round"/>
      <circle cx="4.8" cy="6" r="3" fill="{WHITE}" stroke="context-stroke" stroke-width="1.4"/>
    </marker>

    <!-- ERD Crow's Foot: Mandatory Many (1..*) -->
    <marker id="crow-many" viewBox="0 0 16 12" refX="15" refY="6"
            markerWidth="11.5" markerHeight="9" orient="auto-start-reverse">
      <path d="M 0 6 L 15 6 M 7.5 6 L 15 1.5 M 7.5 6 L 15 10.5 M 6 1.8 L 6 10.2"
            fill="none" stroke="context-stroke" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
    </marker>

    <!-- ERD Crow's Foot: Optional Many (0..*) -->
    <marker id="crow-zero-many" viewBox="0 0 18 12" refX="17" refY="6"
            markerWidth="12.5" markerHeight="9" orient="auto-start-reverse">
      <path d="M 8 6 L 17 6 M 9.5 6 L 17 1.5 M 9.5 6 L 17 10.5"
            fill="none" stroke="context-stroke" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="4.8" cy="6" r="3" fill="{WHITE}" stroke="context-stroke" stroke-width="1.4"/>
    </marker>
  </defs>"""


def svg_doc(
    width: int | float,
    height: int | float,
    body: str | Sequence[str],
    title: str = "",
    subtitle: str = "",
    bg: str = WHITE,
) -> str:
    """Wrap diagram SVG primitives into a complete, valid SVG 1.1 document.

    If `title` is provided, renders a 46px top IEEE header banner (leaving y >= 54 free).
    """
    content = body if isinstance(body, str) else "\n".join(body)
    header_svg = ""
    if title.strip():
        hdr_h = 46
        parts = [
            f'  <rect x="0" y="0" width="{width}" height="{hdr_h}" fill="{NAVY}"/>',
            f'  <rect x="0" y="{hdr_h - 3}" width="{width}" height="3" fill="{BLUE}"/>',
            f'  <text x="22" y="29" font-family="{FONT_FAMILY}" font-size="15.5" '
            f'font-weight="bold" fill="{WHITE}">{esc(title.strip())}</text>',
        ]
        if subtitle.strip():
            parts.append(
                f'  <text x="{width - 22}" y="28" font-family="{FONT_FAMILY}" font-size="11.5" '
                f'fill="#DBEAFE" text-anchor="end">{esc(subtitle.strip())}</text>'
            )
        header_svg = "\n".join(parts) + "\n"

    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
        f'width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'font-family="{FONT_FAMILY}">\n'
        f"{defs_markers()}\n"
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="{bg}"/>\n'
        f"{header_svg}"
        f"{content}\n"
        f"</svg>\n"
    )


def draw_text_multiline(
    x: float,
    y: float,
    lines: str | Sequence[str],
    size: float = 12,
    weight: str = "normal",
    fill: str = TEXT,
    anchor: str = "middle",
    line_height: float = 1.35,
    italic: bool = False,
    font_family: str = FONT_FAMILY,
) -> str:
    """Render one or more lines of crisp vector text starting at baseline `(x, y)`."""
    norm = _norm_lines(lines)
    if not norm:
        return ""
    style_attr = ' font-style="italic"' if italic else ""
    weight_attr = f' font-weight="{esc(weight)}"' if weight and weight != "normal" else ""
    step = round(size * line_height, 2)
    tspans: list[str] = []
    for idx, line in enumerate(norm):
        dy = "0" if idx == 0 else str(step)
        content = esc(line) if line else "&#160;"
        tspans.append(f'<tspan x="{round(x, 2)}" dy="{dy}">{content}</tspan>')
    return (
        f'<text x="{round(x, 2)}" y="{round(y, 2)}" font-family="{font_family}" '
        f'font-size="{size}"{weight_attr}{style_attr} fill="{fill}" text-anchor="{anchor}">'
        + "".join(tspans)
        + "</text>"
    )


def draw_pill_label(
    cx: float,
    cy: float,
    label: str | Sequence[str],
    size: float = 10.8,
    fill: str = TEXT,
    bg: str = WHITE,
    border: str | None = None,
    weight: str = "normal",
    italic: bool = False,
    pad_x: float = 6.0,
    pad_y: float = 3.0,
) -> str:
    """Render a centered text label backed by a crisp pill rectangle so lines never collide."""
    lines = _norm_lines(label)
    if not lines:
        return ""
    is_bold = weight in ("bold", "600", "700")
    max_w = max(estimate_text_width(ln, size=size, bold=is_bold) for ln in lines)
    line_step = size * 1.28
    total_h = size + (len(lines) - 1) * line_step + pad_y * 2
    box_w = max_w + pad_x * 2
    bx = round(cx - box_w / 2, 2)
    by = round(cy - total_h / 2, 2)
    stroke_attr = f' stroke="{border}" stroke-width="1.0"' if border else ' stroke="none"'
    first_y = round(cy - ((len(lines) - 1) * line_step) / 2 + size * 0.35, 2)
    return (
        f'<rect x="{bx}" y="{by}" width="{round(box_w, 2)}" height="{round(total_h, 2)}" '
        f'rx="4" fill="{bg}"{stroke_attr}/>'
        + draw_text_multiline(
            cx,
            first_y,
            lines,
            size=size,
            weight=weight,
            fill=fill,
            anchor="middle",
            line_height=1.28,
            italic=italic,
        )
    )


def draw_box(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str | Sequence[str],
    subtitle_lines: Sequence[str] | str | None = None,
    fill: str = WHITE,
    stroke: str = BLUE,
    header_fill: str | None = None,
    rx: float = 8,
    shadow: bool = True,
    stroke_width: float = 1.6,
    dashed: bool = False,
    stereotype: str = "",
    title_size: float = 12.0,
    subtitle_size: float = 10.6,
    title_fill: str | None = None,
    subtitle_align: str = "middle",
) -> str:
    """Render a UML action/object/package box with shadow-isolated background fill."""
    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)">'
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="none"/>'
            f"</g>"
        )

    dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
    t_lines = _norm_lines(title)
    s_lines = _norm_lines(subtitle_lines)
    st_text = _fmt_stereotype(stereotype)

    if header_fill:
        st_extra = 14 if st_text else 0
        hdr_h = min(h, max(28.0, 14.0 + len(t_lines) * (title_size * 1.3) + st_extra))
        t_color = title_fill or (WHITE if header_fill in _DARK_FILLS else TEXT)
        # Base fill
        parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="none"/>'
        )
        # Top header band with square bottom join when box continues below
        if hdr_h < h - rx:
            parts.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{hdr_h}" rx="{rx}" fill="{header_fill}" stroke="none"/>'
            )
            parts.append(
                f'<rect x="{x}" y="{round(y + hdr_h - rx, 2)}" width="{w}" height="{rx}" fill="{header_fill}" stroke="none"/>'
            )
            parts.append(
                f'<line x1="{x}" y1="{round(y + hdr_h, 2)}" x2="{x + w}" y2="{round(y + hdr_h, 2)}" '
                f'stroke="{stroke}" stroke-width="{max(1.0, stroke_width * 0.8)}"/>'
            )
        else:
            parts.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{header_fill}" stroke="none"/>'
            )
        # Outer crisp border
        parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="none" '
            f'stroke="{stroke}" stroke-width="{stroke_width}"{dash_attr}/>'
        )
        cx = x + w / 2
        cur_y = y + 14 if st_text else y + (hdr_h - (len(t_lines) - 1) * title_size * 1.3) / 2 + title_size * 0.35
        if st_text:
            st_color = "#DBEAFE" if header_fill in _DARK_FILLS else SUBTEXT
            parts.append(draw_text_multiline(cx, y + 13, [st_text], size=9.8, fill=st_color, italic=True))
            cur_y = y + 27
        if t_lines:
            parts.append(draw_text_multiline(cx, cur_y, t_lines, size=title_size, weight="bold", fill=t_color))
        if s_lines:
            body_h = h - hdr_h
            block_h = (len(s_lines) - 1) * (subtitle_size * 1.35)
            sy = y + hdr_h + (body_h - block_h) / 2 + subtitle_size * 0.35
            sx = (x + 12) if subtitle_align == "start" else cx
            parts.append(
                draw_text_multiline(
                    sx,
                    sy,
                    s_lines,
                    size=subtitle_size,
                    fill=SUBTEXT,
                    anchor=subtitle_align,
                    line_height=1.35,
                )
            )
    else:
        parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{stroke_width}"{dash_attr}/>'
        )
        cx = x + w / 2
        t_color = title_fill or TEXT
        t_step = title_size * 1.32
        s_step = subtitle_size * 1.32
        st_h = 14.0 if st_text else 0.0
        t_h = len(t_lines) * t_step if t_lines else 0.0
        gap = 4.0 if (t_lines and s_lines) else 0.0
        s_h = len(s_lines) * s_step if s_lines else 0.0
        total_text_h = st_h + t_h + gap + s_h
        top_cursor = y + (h - total_text_h) / 2
        if st_text:
            parts.append(
                draw_text_multiline(cx, top_cursor + 10, [st_text], size=9.8, fill=SUBTEXT, italic=True)
            )
            top_cursor += st_h
        if t_lines:
            parts.append(
                draw_text_multiline(
                    cx,
                    top_cursor + title_size * 0.85,
                    t_lines,
                    size=title_size,
                    weight="bold",
                    fill=t_color,
                    line_height=1.32,
                )
            )
            top_cursor += t_h + gap
        if s_lines:
            sx = (x + 12) if subtitle_align == "start" else cx
            parts.append(
                draw_text_multiline(
                    sx,
                    top_cursor + subtitle_size * 0.85,
                    s_lines,
                    size=subtitle_size,
                    fill=SUBTEXT,
                    anchor=subtitle_align,
                    line_height=1.32,
                )
            )

    return "\n".join(parts)


def draw_actor(
    cx: float,
    cy: float,
    label: str | Sequence[str],
    stroke: str = NAVY,
    scale: float = 1.0,
    label_size: float = 12.0,
) -> str:
    """Render a textbook UML 2.5 stickman actor centered at `(cx, cy)` with label below."""
    s = scale
    head_cy = round(cy - 20 * s, 2)
    head_r = round(8.5 * s, 2)
    neck_y = round(cy - 11.5 * s, 2)
    arm_y = round(cy - 3.5 * s, 2)
    hip_y = round(cy + 10.5 * s, 2)
    foot_y = round(cy + 27 * s, 2)
    arm_dx = round(15.5 * s, 2)
    leg_dx = round(12.5 * s, 2)
    lbl_y = round(cy + 43 * s, 2)

    parts = [
        f'<circle cx="{cx}" cy="{head_cy}" r="{head_r}" fill="{WHITE}" stroke="{stroke}" stroke-width="2.0"/>',
        f'<path d="M {cx} {neck_y} L {cx} {hip_y} '
        f'M {round(cx - arm_dx, 2)} {arm_y} L {round(cx + arm_dx, 2)} {arm_y} '
        f'M {cx} {hip_y} L {round(cx - leg_dx, 2)} {foot_y} '
        f'M {cx} {hip_y} L {round(cx + leg_dx, 2)} {foot_y}" '
        f'fill="none" stroke="{stroke}" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/>',
        draw_text_multiline(cx, lbl_y, label, size=label_size, weight="bold", fill=TEXT, line_height=1.28),
    ]
    return "\n".join(parts)


def draw_use_case(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    title_lines: str | Sequence[str],
    fill: str = WHITE,
    stroke: str = BLUE,
    shadow: bool = True,
    size: float = 11.5,
    dashed: bool = False,
    stereotype: str = "",
) -> str:
    """Render a UML 2.5 Use Case ellipse with crisp centered Vietnamese text."""
    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)">'
            f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="{fill}" stroke="none"/>'
            f"</g>"
        )
    dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
    parts.append(
        f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="1.6"{dash_attr}/>'
    )
    lines = _norm_lines(title_lines)
    st_text = _fmt_stereotype(stereotype)
    step = size * 1.28
    if st_text:
        total_h = 13.0 + len(lines) * step
        top_y = cy - total_h / 2
        parts.append(draw_text_multiline(cx, top_y + 10, [st_text], size=9.6, fill=SUBTEXT, italic=True))
        first_y = top_y + 13.0 + size * 0.85
    else:
        first_y = cy - ((len(lines) - 1) * step) / 2 + size * 0.35
    parts.append(
        draw_text_multiline(cx, first_y, lines, size=size, weight="600", fill=TEXT, line_height=1.28)
    )
    return "\n".join(parts)


def draw_component(
    x: float,
    y: float,
    w: float,
    h: float,
    name: str | Sequence[str],
    stereotype: str = "component",
    sub: str | Sequence[str] = "",
    fill: str = WHITE,
    stroke: str = BLUE,
    shadow: bool = True,
    rx: float = 6,
) -> str:
    """Render a UML 2.5 Component box with top-right 2-tab component symbol."""
    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)">'
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="none"/>'
            f"</g>"
        )
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="1.6"/>'
    )
    # Top-right UML 2.5 component glyph (main box + 2 left protruding tabs)
    ix = round(x + w - 24, 2)
    iy = round(y + 9, 2)
    parts.append(
        f'<rect x="{ix}" y="{iy}" width="14" height="18" rx="1.2" fill="{WHITE}" '
        f'stroke="{stroke}" stroke-width="1.3"/>'
        f'<rect x="{round(ix - 4, 2)}" y="{round(iy + 3, 2)}" width="7" height="4" rx="0.8" '
        f'fill="{WHITE}" stroke="{stroke}" stroke-width="1.2"/>'
        f'<rect x="{round(ix - 4, 2)}" y="{round(iy + 10.5, 2)}" width="7" height="4" rx="0.8" '
        f'fill="{WHITE}" stroke="{stroke}" stroke-width="1.2"/>'
    )

    st_text = _fmt_stereotype(stereotype) if stereotype else ""
    name_lines = _norm_lines(name)
    sub_lines = _norm_lines(sub)
    cx = x + w / 2 - 4  # slight shift left to visually balance top-right icon

    st_h = 14.0 if st_text else 0.0
    n_h = len(name_lines) * 16.0
    s_h = (len(sub_lines) * 14.0 + 3.0) if sub_lines else 0.0
    top_y = y + (h - (st_h + n_h + s_h)) / 2
    if st_text:
        parts.append(draw_text_multiline(cx, top_y + 10.5, [st_text], size=9.8, fill=SUBTEXT, italic=True))
        top_y += st_h
    if name_lines:
        parts.append(
            draw_text_multiline(cx, top_y + 11.5, name_lines, size=12.2, weight="bold", fill=TEXT, line_height=1.3)
        )
        top_y += n_h + 3.0
    if sub_lines:
        parts.append(
            draw_text_multiline(cx, top_y + 10.0, sub_lines, size=10.5, fill=SUBTEXT, line_height=1.3)
        )
    return "\n".join(parts)


def draw_node_3d(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str | Sequence[str],
    stereotype: str = "device",
    fill: str = LIGHT_BG,
    stroke: str = NAVY,
    depth: float = 14.0,
    sub: str | Sequence[str] = "",
    shadow: bool = True,
    align_top: bool | None = None,
) -> str:
    """Render a UML 2.5 3D Deployment Node cuboid (`(x, y, w, h)` is the front face)."""
    d = depth
    # Outer silhouette polygon for clean single shadow
    sil_pts = (
        f"{x},{y} {round(x + d, 2)},{round(y - d, 2)} {round(x + w + d, 2)},{round(y - d, 2)} "
        f"{round(x + w + d, 2)},{round(y + h - d, 2)} {x + w},{y + h} {x},{y + h}"
    )
    top_pts = (
        f"{x},{y} {round(x + d, 2)},{round(y - d, 2)} "
        f"{round(x + w + d, 2)},{round(y - d, 2)} {x + w},{y}"
    )
    side_pts = (
        f"{x + w},{y} {round(x + w + d, 2)},{round(y - d, 2)} "
        f"{round(x + w + d, 2)},{round(y + h - d, 2)} {x + w},{y + h}"
    )

    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)"><polygon points="{sil_pts}" fill="{fill}" stroke="none"/></g>'
        )

    # Top face (lighter), Right side face (shaded), Front face
    parts.append(
        f'<polygon points="{top_pts}" fill="{WHITE}" stroke="{stroke}" stroke-width="1.5" stroke-linejoin="round"/>'
    )
    parts.append(
        f'<polygon points="{side_pts}" fill="#E2E8F0" stroke="{stroke}" stroke-width="1.5" stroke-linejoin="round"/>'
    )
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
    )

    st_text = _fmt_stereotype(stereotype) if stereotype else ""
    t_lines = _norm_lines(title)
    s_lines = _norm_lines(sub)
    use_top = (h > 100) if align_top is None else align_top
    cx = x + w / 2

    if use_top:
        cur_y = y + 16
        if st_text:
            parts.append(draw_text_multiline(cx, cur_y, [st_text], size=10.0, fill=SUBTEXT, italic=True))
            cur_y += 15
        if t_lines:
            parts.append(draw_text_multiline(cx, cur_y + 2, t_lines, size=12.8, weight="bold", fill=NAVY))
            cur_y += len(t_lines) * 16 + 4
        if s_lines:
            parts.append(draw_text_multiline(cx, cur_y, s_lines, size=10.5, fill=SUBTEXT))
            cur_y += len(s_lines) * 14 + 4
        parts.append(
            f'<line x1="{x + 10}" y1="{round(cur_y, 2)}" x2="{x + w - 10}" y2="{round(cur_y, 2)}" '
            f'stroke="{BORDER}" stroke-width="1.1"/>'
        )
    else:
        st_h = 14.0 if st_text else 0.0
        t_h = len(t_lines) * 16.0
        s_h = (len(s_lines) * 14.0 + 2.0) if s_lines else 0.0
        cur_y = y + (h - (st_h + t_h + s_h)) / 2
        if st_text:
            parts.append(draw_text_multiline(cx, cur_y + 10.5, [st_text], size=9.8, fill=SUBTEXT, italic=True))
            cur_y += st_h
        if t_lines:
            parts.append(draw_text_multiline(cx, cur_y + 12, t_lines, size=12.2, weight="bold", fill=TEXT))
            cur_y += t_h + 2.0
        if s_lines:
            parts.append(draw_text_multiline(cx, cur_y + 10, s_lines, size=10.5, fill=SUBTEXT))
    return "\n".join(parts)


def draw_lifeline(
    cx: float,
    top_y: float,
    bottom_y: float,
    label_lines: str | Sequence[str],
    stereotype: str = "",
    fill: str = WHITE,
    stroke: str = NAVY,
    box_w: float = 148,
    box_h: float = 50,
) -> str:
    """Render a UML 2.5 Sequence Diagram lifeline header box and dashed vertical stem."""
    bx = round(cx - box_w / 2, 2)
    stem_top = round(top_y + box_h, 2)
    box_svg = draw_box(
        bx,
        top_y,
        box_w,
        box_h,
        title=label_lines,
        fill=fill,
        stroke=stroke,
        rx=5,
        shadow=True,
        stereotype=stereotype,
        title_size=11.5,
    )
    stem_svg = (
        f'<line x1="{cx}" y1="{stem_top}" x2="{cx}" y2="{bottom_y}" '
        f'stroke="{GRAY}" stroke-width="1.3" stroke-dasharray="6,4"/>'
    )
    return f"{stem_svg}\n{box_svg}"


def draw_activation(
    cx: float,
    top_y: float,
    bottom_y: float,
    w: float = 12,
    fill: str = "#E0F2FE",
    stroke: str = BLUE,
) -> str:
    """Render an execution specification (activation bar) on a sequence lifeline."""
    bx = round(cx - w / 2, 2)
    bh = max(4.0, round(bottom_y - top_y, 2))
    return (
        f'<rect x="{bx}" y="{top_y}" width="{w}" height="{bh}" rx="1.5" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="1.3"/>'
    )


def draw_msg(
    x1: float,
    x2: float,
    y: float,
    label: str,
    dashed: bool = False,
    async_open: bool = False,
    self_loop: bool = False,
    label_offset: float = -8,
    stroke: str = NAVY,
    loop_w: float = 42,
    loop_h: float = 24,
) -> str:
    """Render a UML 2.5 Sequence message arrow (supports normal and self-call loops)."""
    dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
    marker = "arrow-open" if (async_open or dashed) else "arrow-solid"

    if self_loop or abs(x1 - x2) < 1e-3:
        rx = round(x1 + loop_w, 2)
        by = round(y + loop_h, 2)
        path = (
            f'<path d="M {x1} {y} L {rx} {y} L {rx} {by} L {x2} {by}" '
            f'fill="none" stroke="{stroke}" stroke-width="1.5"{dash_attr} '
            f'marker-end="url(#{marker})" stroke-linejoin="round"/>'
        )
        if not label:
            return path
        # Place self-call label pill cleanly to the right of the loop
        lines = _norm_lines(label)
        max_w = max(estimate_text_width(ln, size=10.5) for ln in lines)
        lbl_cx = round(rx + 8 + max_w / 2 + 5, 2)
        lbl_cy = round(y + loop_h / 2, 2)
        return path + "\n" + draw_pill_label(lbl_cx, lbl_cy, lines, size=10.5, fill=TEXT, bg=WHITE)

    line = (
        f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" '
        f'stroke="{stroke}" stroke-width="1.5"{dash_attr} marker-end="url(#{marker})"/>'
    )
    if not label:
        return line
    mid_x = round((x1 + x2) / 2, 2)
    lbl_y = round(y + label_offset - 2, 2)
    return line + "\n" + draw_pill_label(mid_x, lbl_y, label, size=10.5, fill=TEXT, bg=WHITE, pad_x=5, pad_y=2)


def draw_fragment(
    x: float,
    y: float,
    w: float,
    h: float,
    operator: str,
    guard: str = "",
    alt_divider_y: float | None = None,
    alt_guard2: str = "",
    stroke: str = TEAL,
    fill: str = "none",
    extra_dividers: Sequence[tuple[float, str]] | None = None,
) -> str:
    """Render a UML 2.5 Combined Fragment (`alt`, `opt`, `par`, `loop`) with pentagon tag."""
    op_str = operator.strip()
    tag_w = max(44.0, round(estimate_text_width(op_str, size=10.8, bold=True) + 20, 2))
    tag_h = 21.0
    cut = 7.0
    pent_pts = (
        f"{x},{y} {round(x + tag_w, 2)},{y} {round(x + tag_w, 2)},{round(y + tag_h - cut, 2)} "
        f"{round(x + tag_w - cut, 2)},{round(y + tag_h, 2)} {x},{round(y + tag_h, 2)}"
    )

    def _fmt_guard(g: str) -> str:
        gs = g.strip()
        if not gs:
            return ""
        return gs if (gs.startswith("[") and gs.endswith("]")) else f"[{gs}]"

    parts = [
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="1.5"/>',
        f'<polygon points="{pent_pts}" fill="{TEAL_TINT}" stroke="{stroke}" stroke-width="1.4"/>',
        draw_text_multiline(
            x + (tag_w - 3) / 2,
            y + 14.5,
            [op_str],
            size=10.8,
            weight="bold",
            fill=stroke,
        ),
    ]

    g1 = _fmt_guard(guard)
    if g1:
        gw = estimate_text_width(g1, size=10.3, bold=True)
        gcx = x + tag_w + 10 + gw / 2 + 5
        parts.append(
            draw_pill_label(gcx, y + 11.5, [g1], size=10.3, fill=TEXT, bg=WHITE, weight="600", pad_x=5, pad_y=1.5)
        )

    dividers: list[tuple[float, str]] = []
    if alt_divider_y is not None:
        dividers.append((alt_divider_y, alt_guard2))
    if extra_dividers:
        dividers.extend(extra_dividers)

    for div_y, div_guard in dividers:
        parts.append(
            f'<line x1="{x}" y1="{div_y}" x2="{x + w}" y2="{div_y}" '
            f'stroke="{stroke}" stroke-width="1.3" stroke-dasharray="6,4"/>'
        )
        g2 = _fmt_guard(div_guard)
        if g2:
            gw2 = estimate_text_width(g2, size=10.3, bold=True)
            gcx2 = x + 12 + gw2 / 2 + 5
            parts.append(
                draw_pill_label(
                    gcx2,
                    div_y + 13,
                    [g2],
                    size=10.3,
                    fill=TEXT,
                    bg=WHITE,
                    weight="600",
                    pad_x=5,
                    pad_y=1.5,
                )
            )
    return "\n".join(parts)


def class_box_height(
    attrs: Sequence[str],
    methods: Sequence[str],
    stereotype: str = "",
    row_h: float = 18.5,
) -> float:
    """Compute exact total pixel height of a 3-compartment `draw_class_box`."""
    hdr_h = 44.0 if stereotype.strip() else 32.0
    attr_h = max(14.0, len(attrs) * row_h + 10.0) if attrs else 12.0
    meth_h = max(14.0, len(methods) * row_h + 10.0) if methods else 12.0
    return round(hdr_h + attr_h + meth_h, 2)


def draw_class_box(
    x: float,
    y: float,
    w: float,
    name: str,
    attrs: Sequence[str],
    methods: Sequence[str],
    stereotype: str = "",
    stroke: str = NAVY,
    header_fill: str = NAVY,
    fill: str = WHITE,
    shadow: bool = True,
    row_h: float = 18.5,
    rx: float = 5,
) -> str:
    """Render a 3-compartment UML 2.5 Class / Interface / Dataclass box."""
    st_text = _fmt_stereotype(stereotype)
    hdr_h = 44.0 if st_text else 32.0
    attr_h = max(14.0, len(attrs) * row_h + 10.0) if attrs else 12.0
    total_h = class_box_height(attrs, methods, stereotype=stereotype, row_h=row_h)

    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)">'
            f'<rect x="{x}" y="{y}" width="{w}" height="{total_h}" rx="{rx}" fill="{fill}" stroke="none"/>'
            f"</g>"
        )

    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{total_h}" rx="{rx}" fill="{fill}" stroke="none"/>'
    )
    # Header fill with rounded top corners
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{hdr_h}" rx="{rx}" fill="{header_fill}" stroke="none"/>'
    )
    parts.append(
        f'<rect x="{x}" y="{round(y + hdr_h - rx, 2)}" width="{w}" height="{rx}" fill="{header_fill}" stroke="none"/>'
    )

    hdr_text_color = WHITE if header_fill in _DARK_FILLS else TEXT
    hdr_st_color = "#DBEAFE" if header_fill in _DARK_FILLS else SUBTEXT
    cx = x + w / 2
    if st_text:
        parts.append(draw_text_multiline(cx, y + 15, [st_text], size=9.6, fill=hdr_st_color, italic=True))
        parts.append(
            draw_text_multiline(
                cx,
                y + 33,
                [name],
                size=12.2,
                weight="bold",
                fill=hdr_text_color,
                italic=("interface" in stereotype.lower() or "abstract" in stereotype.lower()),
            )
        )
    else:
        parts.append(draw_text_multiline(cx, y + 21, [name], size=12.2, weight="bold", fill=hdr_text_color))

    # Compartment divider 1 (below header) & attributes
    div1_y = round(y + hdr_h, 2)
    parts.append(
        f'<line x1="{x}" y1="{div1_y}" x2="{x + w}" y2="{div1_y}" stroke="{stroke}" stroke-width="1.3"/>'
    )
    for idx, attr in enumerate(attrs):
        ay = round(div1_y + 16 + idx * row_h, 2)
        parts.append(
            draw_text_multiline(
                x + 10,
                ay,
                [attr],
                size=10.5,
                fill=TEXT,
                anchor="start",
                font_family=MONO_FAMILY,
            )
        )

    # Compartment divider 2 (between attributes and methods) & methods
    div2_y = round(div1_y + attr_h, 2)
    parts.append(
        f'<line x1="{x}" y1="{div2_y}" x2="{x + w}" y2="{div2_y}" stroke="{BORDER}" stroke-width="1.2"/>'
    )
    for idx, meth in enumerate(methods):
        my = round(div2_y + 16 + idx * row_h, 2)
        parts.append(
            draw_text_multiline(
                x + 10,
                my,
                [meth],
                size=10.5,
                fill=NAVY,
                anchor="start",
                font_family=MONO_FAMILY,
            )
        )

    # Crisp outer border on top
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{total_h}" rx="{rx}" fill="none" '
        f'stroke="{stroke}" stroke-width="1.6"/>'
    )
    return "\n".join(parts)


_KNOWN_ERD_KEYS = frozenset({"PK", "FK", "PK,FK", "PK/FK", "UK", "IDX", "UQ"})


def _parse_erd_col(col: Any) -> tuple[str, str, str]:
    """Normalize an ERD column entry into `(col_name, col_type, key_badge)`.

    Accepts:
      - `(col_name, col_type)`
      - `(col_name, col_type, key_badge)`
      - `(key_badge, col_name, col_type)`
      - `{"name": ..., "type": ..., "key": ...}`
    """
    if isinstance(col, dict):
        return (
            str(col.get("name", "")),
            str(col.get("type", "")),
            str(col.get("key", "")).strip().upper(),
        )
    seq = list(col)
    if len(seq) == 2:
        return (str(seq[0]), str(seq[1]), "")
    if len(seq) >= 3:
        a, b, c = str(seq[0]).strip(), str(seq[1]).strip(), str(seq[2]).strip()
        if a.upper() in _KNOWN_ERD_KEYS and c.upper() not in _KNOWN_ERD_KEYS:
            return (b, c, a.upper())
        return (a, b, c.upper())
    return (str(seq[0]) if seq else "", "", "")


def erd_table_height(columns: Sequence[Any], row_h: float = 21.0, hdr_h: float = 32.0) -> float:
    """Compute exact total pixel height of an ERD table box produced by `draw_erd_table`."""
    body_h = max(18.0, len(columns) * row_h + 10.0)
    return round(hdr_h + body_h, 2)


def draw_erd_table(
    x: float,
    y: float,
    w: float,
    table_name: str,
    columns: Sequence[Any],
    schema_color: str = BLUE,
    fill: str = WHITE,
    shadow: bool = True,
    row_h: float = 21.0,
    rx: float = 6,
) -> str:
    """Render an ERD entity table with colored schema header, PK/FK badges, and SQL types."""
    hdr_h = 32.0
    total_h = erd_table_height(columns, row_h=row_h, hdr_h=hdr_h)

    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)">'
            f'<rect x="{x}" y="{y}" width="{w}" height="{total_h}" rx="{rx}" fill="{fill}" stroke="none"/>'
            f"</g>"
        )

    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{total_h}" rx="{rx}" fill="{fill}" stroke="none"/>'
    )
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{hdr_h}" rx="{rx}" fill="{schema_color}" stroke="none"/>'
    )
    parts.append(
        f'<rect x="{x}" y="{round(y + hdr_h - rx, 2)}" width="{w}" height="{rx}" fill="{schema_color}" stroke="none"/>'
    )
    hdr_fg = WHITE if schema_color in _DARK_FILLS else TEXT
    parts.append(
        draw_text_multiline(
            x + w / 2,
            y + 21,
            [table_name],
            size=11.8,
            weight="bold",
            fill=hdr_fg,
            font_family=MONO_FAMILY,
        )
    )
    parts.append(
        f'<line x1="{x}" y1="{y + hdr_h}" x2="{x + w}" y2="{y + hdr_h}" '
        f'stroke="{schema_color}" stroke-width="1.3"/>'
    )

    badge_col_w = 44.0
    for idx, raw_col in enumerate(columns):
        cname, ctype, key = _parse_erd_col(raw_col)
        ry = round(y + hdr_h + 5 + idx * row_h, 2)
        text_y = round(ry + 14, 2)
        if idx % 2 == 1:
            parts.append(
                f'<rect x="{x + 1}" y="{ry}" width="{w - 2}" height="{row_h}" fill="{LIGHT_BG}" stroke="none"/>'
            )
        if key:
            is_pk = "PK" in key
            b_bg = "#FEF3C7" if is_pk else "#E0F2FE"
            b_fg = "#B45309" if is_pk else BLUE
            b_bd = "#F59E0B" if is_pk else "#7DD3FC"
            bw = 36.0 if len(key) > 2 else 26.0
            bx = round(x + 8, 2)
            by = round(ry + 3, 2)
            parts.append(
                f'<rect x="{bx}" y="{by}" width="{bw}" height="14.5" rx="3" '
                f'fill="{b_bg}" stroke="{b_bd}" stroke-width="0.9"/>'
            )
            parts.append(
                draw_text_multiline(
                    bx + bw / 2,
                    by + 10.6,
                    [key],
                    size=8.6,
                    weight="bold",
                    fill=b_fg,
                    font_family=MONO_FAMILY,
                )
            )
        name_x = round(x + badge_col_w, 2)
        parts.append(
            draw_text_multiline(
                name_x,
                text_y,
                [cname],
                size=10.4,
                weight="bold" if "PK" in key else "normal",
                fill=TEXT,
                anchor="start",
                font_family=MONO_FAMILY,
            )
        )
        if ctype:
            parts.append(
                draw_text_multiline(
                    round(x + w - 10, 2),
                    text_y,
                    [ctype],
                    size=9.6,
                    fill=SUBTEXT,
                    anchor="end",
                    font_family=MONO_FAMILY,
                )
            )

    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{total_h}" rx="{rx}" fill="none" '
        f'stroke="{schema_color}" stroke-width="1.6"/>'
    )
    return "\n".join(parts)


def draw_swimlane(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str | Sequence[str],
    header_fill: str = NAVY,
    fill: str = LIGHT_BG,
    stroke: str = BORDER,
    header_h: float = 42.0,
) -> str:
    """Render a vertical UML 2.5 Activity Swimlane partition."""
    t_lines = _norm_lines(title)
    fg = WHITE if header_fill in _DARK_FILLS else TEXT
    step = 15.0
    first_y = y + (header_h - (len(t_lines) - 1) * step) / 2 + 4.5
    return "\n".join(
        [
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>',
            f'<rect x="{x}" y="{y}" width="{w}" height="{header_h}" fill="{header_fill}" stroke="{header_fill}" stroke-width="1.2"/>',
            draw_text_multiline(
                x + w / 2,
                first_y,
                t_lines,
                size=12.2,
                weight="bold",
                fill=fg,
                line_height=1.22,
            ),
        ]
    )


def draw_initial_node(cx: float, cy: float, r: float = 10.0, fill: str = NAVY) -> str:
    """Render a UML 2.5 Activity Initial Node (filled circle)."""
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" stroke="none"/>'


def draw_final_node(cx: float, cy: float, r: float = 12.5, stroke: str = NAVY, fill: str = NAVY) -> str:
    """Render a UML 2.5 Activity Final Node (bullseye outer ring + inner filled circle)."""
    inner_r = round(r * 0.58, 2)
    return (
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{WHITE}" stroke="{stroke}" stroke-width="2.0"/>'
        f'<circle cx="{cx}" cy="{cy}" r="{inner_r}" fill="{fill}" stroke="none"/>'
    )


def draw_diamond(
    cx: float,
    cy: float,
    rw: float,
    rh: float,
    label: str | Sequence[str] = "",
    fill: str = ORANGE_TINT,
    stroke: str = ORANGE,
    shadow: bool = True,
    size: float = 10.3,
) -> str:
    """Render a UML 2.5 Decision / Merge diamond centered at `(cx, cy)`."""
    pts = (
        f"{cx},{round(cy - rh, 2)} {round(cx + rw, 2)},{cy} "
        f"{cx},{round(cy + rh, 2)} {round(cx - rw, 2)},{cy}"
    )
    parts: list[str] = []
    if shadow and fill != "none":
        parts.append(
            f'<g filter="url(#shadow)"><polygon points="{pts}" fill="{fill}" stroke="none"/></g>'
        )
    parts.append(
        f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="1.6" stroke-linejoin="round"/>'
    )
    lines = _norm_lines(label)
    if lines:
        step = size * 1.22
        first_y = cy - ((len(lines) - 1) * step) / 2 + size * 0.35
        parts.append(
            draw_text_multiline(cx, first_y, lines, size=size, weight="bold", fill=TEXT, line_height=1.22)
        )
    return "\n".join(parts)


def draw_fork_bar(
    x: float,
    y: float,
    w: float,
    h: float = 6.0,
    fill: str = NAVY,
    rx: float = 2.5,
) -> str:
    """Render a UML 2.5 Fork / Join synchronization bar."""
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="none"/>'


def _build_rounded_polyline_d(points: Sequence[tuple[float, float]], radius: float = 5.0) -> str:
    """Build an SVG path `d` string through `points` with subtle rounded corners."""
    if len(points) < 2:
        return ""
    if len(points) == 2 or radius <= 0:
        return "M " + " L ".join(f"{round(px, 2)} {round(py, 2)}" for px, py in points)

    cmds = [f"M {round(points[0][0], 2)} {round(points[0][1], 2)}"]
    for i in range(1, len(points) - 1):
        p_prev = points[i - 1]
        p_curr = points[i]
        p_next = points[i + 1]
        v1x, v1y = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
        v2x, v2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
        len1 = math.hypot(v1x, v1y)
        len2 = math.hypot(v2x, v2y)
        if len1 < 1e-3 or len2 < 1e-3:
            continue
        r = min(radius, len1 * 0.4, len2 * 0.4)
        # Collinear check
        cross = abs(v1x * v2y - v1y * v2x) / (len1 * len2)
        if cross < 1e-2 or r < 1.0:
            cmds.append(f"L {round(p_curr[0], 2)} {round(p_curr[1], 2)}")
            continue
        in_x = p_curr[0] - (v1x / len1) * r
        in_y = p_curr[1] - (v1y / len1) * r
        out_x = p_curr[0] + (v2x / len2) * r
        out_y = p_curr[1] + (v2y / len2) * r
        cmds.append(f"L {round(in_x, 2)} {round(in_y, 2)}")
        cmds.append(
            f"Q {round(p_curr[0], 2)} {round(p_curr[1], 2)} {round(out_x, 2)} {round(out_y, 2)}"
        )
    cmds.append(f"L {round(points[-1][0], 2)} {round(points[-1][1], 2)}")
    return " ".join(cmds)


def _default_polyline_label_pos(points: Sequence[tuple[float, float]]) -> tuple[float, float]:
    """Pick midpoint of the longest segment in `points` for default label placement."""
    if len(points) == 1:
        return points[0]
    best_mid = ((points[0][0] + points[-1][0]) / 2, (points[0][1] + points[-1][1]) / 2)
    best_len = -1.0
    for i in range(len(points) - 1):
        x1, y1 = points[i]
        x2, y2 = points[i + 1]
        seg_len = math.hypot(x2 - x1, y2 - y1)
        if seg_len > best_len:
            best_len = seg_len
            best_mid = ((x1 + x2) / 2, (y1 + y2) / 2)
    return (round(best_mid[0], 2), round(best_mid[1], 2))


def draw_polyline_arrow(
    points: Sequence[tuple[float, float]],
    marker_end: str | None = "arrow-solid",
    marker_start: str | None = None,
    dashed: bool = False,
    stroke: str = GRAY,
    stroke_width: float = 1.5,
    label: str | Sequence[str] = "",
    label_pos: tuple[float, float] | None = None,
    corner_radius: float = 5.0,
    label_fill: str | None = None,
    label_bg: str = WHITE,
    label_border: str | None = None,
    label_size: float = 10.5,
    label_italic: bool = False,
    label_weight: str = "normal",
) -> str:
    """Render an orthogonal or multi-point connector with optional markers and white-pill label."""
    if len(points) < 2:
        return ""
    d = _build_rounded_polyline_d(points, radius=corner_radius)
    dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
    m_start = f' marker-start="url(#{marker_start})"' if marker_start else ""
    m_end = f' marker-end="url(#{marker_end})"' if marker_end else ""
    path_svg = (
        f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{stroke_width}"'
        f'{dash_attr}{m_start}{m_end} stroke-linecap="round" stroke-linejoin="round"/>'
    )
    lines = _norm_lines(label)
    if not lines:
        return path_svg
    lx, ly = label_pos if label_pos is not None else _default_polyline_label_pos(points)
    fg = label_fill or (stroke if stroke in _DARK_FILLS and stroke != GRAY else TEXT)
    pill_svg = draw_pill_label(
        lx,
        ly,
        lines,
        size=label_size,
        fill=fg,
        bg=label_bg,
        border=label_border,
        weight=label_weight,
        italic=label_italic,
        pad_x=7.5,
        pad_y=2.6,
    )
    return f"{path_svg}\n{pill_svg}"
