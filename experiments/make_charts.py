"""Part 5: figures for the report, drawn from the saved experiment results.

Run after run_tamper.py and run_benchmark.py:
  python experiments/make_charts.py
Writes PNG (300 dpi, for Word) and PDF (vector) files to results/figures/:
  fig_tamper_outcomes   outcome of every threat for every insider
  fig_latency           mean latency per operation, blockchain vs baseline
  fig_gas               gas per write operation on the blockchain
"""
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
FIGURES = RESULTS / "figures"

# palette: categorical slots 1-2 and the fixed status colors
BLOCKCHAIN = "#257de0"
BASELINE = "#f47230"
STATUS = {"PREVENTED": ("#0aac23", "#191919", "\u2713 Prevented"),
          "DETECTED": ("#fbb315", "#191919", "! Detected"),
          "UNDETECTED": ("#dc3c3d", "#ffffff", "\u2717 Undetected")}
INK, INK_2, GRID = "#191919", "#666666", "#e6e6e6"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "text.color": INK, "axes.labelcolor": INK_2,
    "xtick.color": INK_2, "ytick.color": INK, "axes.edgecolor": GRID, "hatch.linewidth": 0.6,
})


def save(fig, name: str) -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    for ext in ("png", "pdf"):
        fig.savefig(FIGURES / f"{name}.{ext}", dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"  results/figures/{name}.png (+ .pdf)")


def clean_axes(ax, grid_axis: str) -> None:
    for side in ("top", "right", "bottom", "left"):
        ax.spines[side].set_visible(False)
    ax.grid(axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)


# ---------------------------------------------------------------------- tamper matrix
def tamper_figure() -> None:
    results = json.loads((RESULTS / "tamper-results.json").read_text())
    threats = [("T1", "Alter\nresult"), ("T2", "Hide\nissue"), ("T3", "Forge\napproval"),
               ("T4", "Backdate\nrecords"), ("T5", "Erase issue\nhistory")]
    rows = [("baseline", "actor", "Actor account"),
            ("baseline", "dba_on", "DB admin, triggers on"),
            ("baseline", "dba_off", "DB admin, triggers off"),
            ("baseline", "dba_cover", "DB admin, triggers off\n+ audit log rewritten"),
            ("blockchain", "actor", "Actor account"),
            ("blockchain", "admin", "Contract admin"),
            ("node", "node_operator", "Node operator\n(single node)")]
    cell = {(r["system"], r["level"], r["threat"]): r["outcome"] for r in results}

    fig, ax = plt.subplots(figsize=(7.2, 4.6))
    w, h, gap = 1.0, 0.72, 0.05
    y_positions = []
    y = 0.0
    for i, (system, level, label) in enumerate(rows):
        if i == 4:
            y += 0.5  # space between the two systems
        y_positions.append(y)
        for j, (t, _) in enumerate(threats):
            out = cell.get((system, level, t))
            fill, text_color, text = STATUS[out]
            ax.add_patch(FancyBboxPatch((j * w + gap, -y - h + gap), w - 2 * gap, h - 2 * gap,
                                        boxstyle="round,pad=0,rounding_size=0.06",
                                        facecolor=fill, edgecolor="white", linewidth=1.5))
            ax.text(j * w + w / 2, -y - h / 2, text, ha="center", va="center", fontsize=6.4,
                    color=text_color, fontweight="bold")
        ax.text(-0.08, -y - h / 2, label, ha="right", va="center", fontsize=7.6, color=INK)
        y += h
    for j, (t, name) in enumerate(threats):
        ax.text(j * w + w / 2, 0.5, f"{t}\n{name}", ha="center", va="bottom", fontsize=7.6, color=INK)
    # system labels, above the first row of each system
    for row_index, title in [(0, "Centralized baseline (PostgreSQL + audit log)"), (4, "Blockchain (DQGovernance)")]:
        ax.text(-1.95, -y_positions[row_index] + 0.08, title, ha="left", va="bottom",
                fontsize=8.0, fontweight="bold", color=INK)
    ax.set_xlim(-2.0, len(threats) * w)
    ax.set_ylim(-y - 0.05, 1.45)
    ax.axis("off")
    save(fig, "fig_tamper_outcomes")


# ---------------------------------------------------------------------- latency
def latency_figure(bench: dict) -> None:
    summary = bench["summary"]
    labels = [r["operation"] for r in summary]
    chain = [r["chain_latency_ms"]["mean"] for r in summary]
    base = [r["baseline_latency_ms"]["mean"] for r in summary]

    fig, ax = plt.subplots(figsize=(6.6, 3.5))
    bar = 0.36
    ys = list(range(len(labels)))
    ax.barh([y - bar / 2 - 0.02 for y in ys], chain, height=bar, color=BLOCKCHAIN, label="Blockchain")
    ax.barh([y + bar / 2 + 0.02 for y in ys], base, height=bar, color=BASELINE, label="Centralized baseline",
            hatch="////", edgecolor="#ffffff", linewidth=0)
    for y, v in zip(ys, chain):
        ax.text(v * 1.08, y - bar / 2 - 0.02, f"{v:.1f} ms", va="center", fontsize=7.5, color=INK)
    for y, v in zip(ys, base):
        ax.text(v * 1.08, y + bar / 2 + 0.02, f"{v:.2f} ms", va="center", fontsize=7.5, color=INK)
    ax.set_xscale("log")
    # axis from the power of ten below the smallest bar to the one above the largest label
    low = 10 ** math.floor(math.log10(min(chain + base) / 1.5))
    high = 10 ** math.ceil(math.log10(max(chain + base) * 4))
    ticks = [10 ** k for k in range(round(math.log10(low)), round(math.log10(high)) + 1)]
    ax.set_xlim(low, high)
    ax.set_xticks(ticks, [f"{t:g}" for t in ticks])
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_yticks(ys, labels)
    ax.invert_yaxis()
    ax.set_xlabel(f"Mean latency per operation, ms (log scale), {bench['runs']} runs")
    clean_axes(ax, "x")
    ax.legend(loc="lower center", bbox_to_anchor=(0.4, 1.0), ncol=2, frameon=False, fontsize=8.5)
    save(fig, "fig_latency")


# ---------------------------------------------------------------------- gas
def gas_figure(bench: dict) -> None:
    rows = [r for r in bench["summary"] if r["gas"]]
    labels = [r["operation"] for r in rows]
    gas = [r["gas"]["mean"] for r in rows]
    fig, ax = plt.subplots(figsize=(6.6, 2.9))
    ys = list(range(len(labels)))
    ax.barh(ys, gas, height=0.5, color=BLOCKCHAIN)
    for y, v in zip(ys, gas):
        ax.text(v + max(gas) * 0.015, y, f"{v:,.0f}", va="center", fontsize=7.5, color=INK)
    ax.set_yticks(ys, labels)
    ax.invert_yaxis()
    ax.set_xlim(0, max(gas) * 1.15)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1000:.0f}k"))
    ax.set_xlabel("Gas used per transaction (mean). Full workflow: "
                  f"{bench['workflow']['chain_gas']:,.0f} gas; deployment: {bench['deploy_gas']:,} gas")
    clean_axes(ax, "x")
    save(fig, "fig_gas")


def main() -> None:
    print("Figures:")
    if (RESULTS / "tamper-results.json").exists():
        tamper_figure()
    else:
        print("  (skipped tamper figure: run experiments/run_tamper.py first)")
    if (RESULTS / "benchmark.json").exists():
        bench = json.loads((RESULTS / "benchmark.json").read_text())
        latency_figure(bench)
        gas_figure(bench)
    else:
        print("  (skipped latency and gas figures: run experiments/run_benchmark.py first)")


if __name__ == "__main__":
    main()