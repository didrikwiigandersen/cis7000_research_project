#!/usr/bin/env python3
"""Rebuild the experimental figures and tables from the measurements in data/."""
import argparse
from pathlib import Path
import shutil
import subprocess

from analysis.analyze import run
from analysis.build_samples import summarize as build_samples
from analysis.repair_projects import repair_projects
from analysis.report import project_gains, repair_table, workflow_metrics
from analysis.verify import verify

ROOT = Path(__file__).resolve().parent


def render_png(src, poppler):
    dpi = 600
    if poppler:
        subprocess.run(
            [poppler, "-r", str(dpi), "-singlefile", "-png", str(src), str(src.with_suffix(""))],
            check=True,
        )
    else:
        import pypdfium2 as pdf

        with pdf.PdfDocument(src) as doc:
            image = doc[0].render(scale=dpi / 72).to_pil()
            image.save(src.with_suffix(".png"), dpi=(dpi, dpi))


def draw_figures(folder, live, scaling, gains, poppler):
    from analysis.bars import draw_bars
    from analysis.returns import draw_returns

    folder.mkdir(parents=True, exist_ok=True)
    draw_bars(live, scaling, folder)
    draw_returns(gains, folder / "figure_3_returns.pdf")
    for name in ("1_live", "2_workflow", "3_returns", "5_web"):
        render_png(folder / f"figure_{name}.pdf", poppler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "generated", help="Output directory")
    parser.add_argument("--numbers-only", action="store_true", help="Rebuild tables without graphics packages")
    parser.add_argument("--poppler", action="store_true", help="Render PNGs with pdftoppm instead of PDFium")
    args = parser.parse_args()
    data = ROOT / "data"
    tables = args.out / "tables"

    live, scaling = run(data / "events.json.gz", tables)
    gains = project_gains(tables, scaling)
    repairs = repair_table(tables, scaling)
    metrics = workflow_metrics(tables, scaling)
    verify(tables, data, live, scaling, gains, repairs, metrics)
    build_samples(data, tables)
    repair_projects(data, tables)
    reductions = ", ".join(f"{r['category']} {r['workflow_reduction_pct']:.1f}%" for r in metrics)
    print(f"Estimated workflow latency reductions from 1 to 64 cores: {reductions}")

    if not args.numbers_only:
        poppler = shutil.which("pdftoppm") if args.poppler else None
        if args.poppler and not poppler:
            parser.error("pdftoppm unavailable. Omit --poppler to use PDFium.")
        try:
            draw_figures(args.out / "figures", live, scaling, gains, poppler)
        except ImportError as exc:
            parser.error(f"{exc}. Run pip install -r requirements.txt or use --numbers-only.")
    print(f"Saved results to {args.out.resolve()}")


if __name__ == "__main__":
    main()
