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
    m = result.metrics
    fig = plt.figure(figsize=(12, 8), facecolor="#f4f7fa")
    gs = fig.add_gridspec(2, 3, height_ratios=[1.05, 1.4], left=.07, right=.97, top=.755, bottom=.10, hspace=.48, wspace=.45)
    palette = {"teal": "#157d76", "navy": "#173451", "gold": "#d49a32"}
    fig.text(.07, .95, "STORE MASTER DATA  /  QUALITY REPORT", color=palette["navy"], fontsize=17, weight="bold")
    fig.text(.07, .91, "Synthetic retail ETL · Germany + Romania · WGS84 (EPSG:4326)", color="#4c6478", fontsize=11)
    for i, (label, value, color) in enumerate([
        ("LOGICAL RECORDS", str(m["logical_records"]), palette["navy"]),
        ("VALID", str(m["valid"]), palette["teal"]),
        ("REJECTED", str(m["rejected"]), palette["gold"]),
        ("VALID SHARE", f'{m["valid_share_percent"]:.1f}%', palette["teal"]),
    ]):
        x = .07 + i * .235
        fig.text(x, .865, label, color="#4c6478", fontsize=9, weight="bold")
        fig.text(x, .825, value, color=color, fontsize=22, weight="bold")
    ax = fig.add_subplot(gs[0, :])
    rules = list(m["rejected_by_rule"])
    counts = list(m["rejected_by_rule"].values())
    bars = ax.bar(rules, counts, color=palette["gold"], width=.54)
    ax.bar_label(bars, padding=3, color=palette["navy"], fontsize=10)
    ax.set_ylim(0, max(counts + [1]) + max(1, max(counts + [1]) * .28))
    ax.set_title("Rejected records by first failing rule", loc="left", color=palette["navy"], fontsize=12, weight="bold", pad=10)
    ax.set_ylabel("Records", color="#4c6478")
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.spines[["right", "top"]].set_visible(False)
    ax.grid(axis="y", alpha=.18)
    ax.set_axisbelow(True)
    # Separate coordinate extent panels avoid implying an administrative boundary.
    for ci, country in enumerate(("DE", "RO")):
        ma = fig.add_subplot(gs[1, ci])
        rows = result.valid[result.valid.country == country]
        if len(rows):
            ma.scatter(rows.lon, rows.lat, s=12, c=palette["teal"], alpha=.72, edgecolors="none")
        box = BBOX[country]
        ma.set_xlim(box[0], box[2]); ma.set_ylim(box[1], box[3])
        ma.set_title(f'{"Germany" if country == "DE" else "Romania"} · {len(rows)} valid', color=palette["navy"], fontsize=11, weight="bold")
        ma.set_xlabel("Longitude (°)", fontsize=9); ma.set_ylabel("Latitude (°)", fontsize=9)
        ma.tick_params(labelsize=8); ma.grid(alpha=.22)
        ma.spines[["right", "top"]].set_visible(False)
    notes = fig.add_subplot(gs[1, 2]); notes.axis("off")
    notes.text(0, 1, "Validation contract", fontsize=12, weight="bold", color=palette["navy"], va="top")
    labels = ["R1  Missing business data", "R2  Missing location", "R3  Duplicate store ID", "R4  Missing geometry", "R5  Location plausibility", "R6  Mandatory field", "R7  Business value"]
    notes.text(0, .85, "\n".join(labels), fontsize=10, color="#40576a", va="top", linespacing=1.6)
    fig.text(.07, .035, "Points shown in coordinate extents only; no administrative boundaries. Counts use one logical record per location or unmatched business row.", fontsize=8.5, color="#4c6478")
    fig.savefig(path, dpi=140, facecolor=fig.get_facecolor())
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
