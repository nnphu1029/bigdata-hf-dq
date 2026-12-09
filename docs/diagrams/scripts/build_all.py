#!/usr/bin/env python3
"""Build pipeline for all 7 Software Engineering diagrams (SVG -> PNG + Vector PDF)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent
DIAGRAMS_DIR = SCRIPTS_DIR.parent
SVG_DIR = DIAGRAMS_DIR / "svg"
PNG_DIR = DIAGRAMS_DIR / "png"
PDF_DIR = DIAGRAMS_DIR / "pdf"

EXPECTED_STEMS = (
    "01_use_case",
    "02_activity_workflow",
    "03_seq_harmonization",
    "04_seq_dq_gold",
    "05_class_diagram",
    "06_erd_medallion",
    "07_component_deployment",
)


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        msg = (
            f"Command failed ({result.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )
        raise RuntimeError(msg)
    return result


def main() -> int:
    rsvg = shutil.which("rsvg-convert")
    if not rsvg:
        raise FileNotFoundError(
            "rsvg-convert not found in PATH. Install librsvg (e.g. librsvg2-bin / librsvg) to build PNG and PDF."
        )

    gen_scripts = sorted(SCRIPTS_DIR.glob("gen_*.py"))
    if len(gen_scripts) != len(EXPECTED_STEMS):
        raise RuntimeError(
            f"Expected {len(EXPECTED_STEMS)} gen_*.py scripts in {SCRIPTS_DIR}, found {len(gen_scripts)}: "
            f"{[p.name for p in gen_scripts]}"
        )

    SVG_DIR.mkdir(parents=True, exist_ok=True)
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    PDF_DIR.mkdir(parents=True, exist_ok=True)

    print(f"[1/3] Executing {len(gen_scripts)} diagram generator scripts...")
    for script in gen_scripts:
        res = _run([sys.executable, str(script)], cwd=DIAGRAMS_DIR.parent.parent)
        out_line = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else "OK"
        print(f"  - {script.name}: {out_line}")

    print("[2/3] Compiling SVGs to PNG (2400px width) and vector PDF via rsvg-convert...")
    for stem in EXPECTED_STEMS:
        svg_path = SVG_DIR / f"{stem}.svg"
        png_path = PNG_DIR / f"{stem}.png"
        pdf_path = PDF_DIR / f"{stem}.pdf"
        if not svg_path.is_file():
            raise FileNotFoundError(f"Missing generated SVG: {svg_path}")

        _run([rsvg, "-w", "2400", "-o", str(png_path), str(svg_path)])
        _run([rsvg, "-f", "pdf", "-o", str(pdf_path), str(svg_path)])

    print("[3/3] Verifying outputs (7 SVG + 7 PNG + 7 PDF):")
    print(f"{'Diagram':<26} {'SVG (KB)':>10} {'PNG (KB)':>10} {'PDF (KB)':>10}")
    print("-" * 60)
    for stem in EXPECTED_STEMS:
        svg_path = SVG_DIR / f"{stem}.svg"
        png_path = PNG_DIR / f"{stem}.png"
        pdf_path = PDF_DIR / f"{stem}.pdf"
        for p in (svg_path, png_path, pdf_path):
            if not p.is_file() or p.stat().st_size <= 0:
                raise AssertionError(f"Output missing or empty: {p}")

        print(
            f"{stem:<26} "
            f"{svg_path.stat().st_size / 1024:>10.1f} "
            f"{png_path.stat().st_size / 1024:>10.1f} "
            f"{pdf_path.stat().st_size / 1024:>10.1f}"
        )

    print("-" * 60)
    print("All 21 diagram artifacts built and verified successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
