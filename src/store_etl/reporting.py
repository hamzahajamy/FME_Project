"""Export a GIS-ready dataset, traceable rejects, metrics and a visual report."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from matplotlib.ticker import MaxNLocator

from .pipeline import BBOX, Result


def draw_report(result: Result, path: Path):
    """Produce a compact, print-friendly QA figure, not a dashboard."""
    m = result.metrics
    ink = "#252525"
    muted = "#555555"
    blue = "#53758b"
    labels = [
        "R1  Missing business data",
        "R2  Missing location",
        "R3  Duplicate store ID",
        "R4  Missing geometry",
        "R5  Location plausibility",
        "R6  Mandatory field",
        "R7  Invalid field value",
    ]
    with plt.rc_context({
        "font.family": ["Liberation Sans", "DejaVu Sans"],
        "font.size": 10,
        "text.color": ink,
        "axes.labelcolor": ink,
        "axes.edgecolor": "#999999",
        "axes.linewidth": 0.6,
        "xtick.color": muted,
        "ytick.color": muted,
        "grid.color": "#d8d8d8",
        "grid.linewidth": 0.5,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
    }):
        fig = plt.figure(figsize=(10.5, 7.6))
        fig.text(.075, .945, "Store master data – quality report", fontsize=18, weight="normal")
        fig.text(.075, .910, "Synthetic retail data | Germany and Romania | WGS84 (EPSG:4326)", fontsize=10, color=muted)

        # A plain summary row is easier to scan in a PDF or repository README.
        fields = [
            ("Records processed", str(m["logical_records"])),
            ("Valid", str(m["valid"])),
            ("Rejected", str(m["rejected"])),
            ("Valid share", f'{m["valid_share_percent"]:.1f}%'),
        ]
        for x, (label, value) in zip((.075, .39, .59, .77), fields):
            fig.text(x, .858, label, fontsize=9, color=muted)
            fig.text(x, .828, value, fontsize=13)
        fig.add_artist(plt.Line2D([.075, .94], [.806, .806], transform=fig.transFigure, color="#c5c5c5", linewidth=.7))

        fig.text(.075, .768, "Rejected records by first failing rule", fontsize=12, weight="semibold")
        ax = fig.add_axes([.32, .472, .62, .265])
        counts = [m["rejected_by_rule"][f"R{i}"] for i in range(1, 8)]
        bars = ax.barh(labels, counts, height=.55, color=blue)
        ax.invert_yaxis()
        ax.bar_label(bars, padding=4, fontsize=9, color=ink)
        ax.set_xlim(0, max(counts + [1]) + max(1, max(counts + [1]) * .20))
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        ax.set_xlabel("Number of records", fontsize=10, labelpad=5)
        ax.tick_params(axis="y", length=0, pad=6, labelsize=10)
        ax.tick_params(axis="x", labelsize=9, length=3)
        ax.grid(axis="x")
        ax.set_axisbelow(True)
        ax.spines[["right", "top", "left"]].set_visible(False)

        fig.text(.075, .380, "Valid store locations", fontsize=12, weight="semibold")
        for xpos, country, name in ((.137, "DE", "Germany"), (.590, "RO", "Romania")):
            ma = fig.add_axes([xpos, .126, .330, .205])
            rows = result.valid[result.valid.country == country]
            if len(rows):
                ma.scatter(rows.lon, rows.lat, s=12, c=blue, alpha=.62, edgecolors="none")
            x0, y0, x1, y1 = BBOX[country]
            ma.set_xlim(x0, x1)
            ma.set_ylim(y0, y1)
            ma.set_title(f"{name} (n = {len(rows)})", fontsize=10, pad=5)
            ma.set_xlabel("Longitude (°)", fontsize=9, labelpad=3)
            ma.set_ylabel("Latitude (°)", fontsize=9, labelpad=3)
            ma.xaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
            ma.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
            ma.tick_params(labelsize=8, length=3)
            ma.grid(True, linestyle=":")
            ma.set_axisbelow(True)
            ma.spines[["right", "top"]].set_visible(False)
        fig.text(.075, .037, "Note: One logical record per location or unmatched business row. Coordinate plots do not depict country boundaries.", fontsize=8.5, color=muted)
        fig.savefig(path, dpi=150)
        plt.close(fig)


def export_result(result: Result, output_dir):
    """Prepare all deliverables before replacing existing output files."""
    out = Path(output_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="store-etl-", dir=out.parent) as tmp:
        stage = Path(tmp)
        result.valid.to_file(stage / "stores_valid.gpkg", layer="stores_valid", driver="GPKG", engine="pyogrio", geometry_type="Point", index=False)
        result.rejected.to_csv(stage / "stores_rejected.csv", index=False, encoding="utf-8")
        result.quality_summary.to_csv(stage / "quality_summary.csv", index=False, encoding="utf-8")
        (stage / "summary.json").write_text(json.dumps(result.metrics, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        draw_report(result, stage / "quality_report.png")
        out.mkdir(parents=True, exist_ok=True)
        for path in stage.iterdir():
            path.replace(out / path.name)
