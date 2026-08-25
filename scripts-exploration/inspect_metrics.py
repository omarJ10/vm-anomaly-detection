#!/usr/bin/env python3
"""
inspect_metrics.py

Quick sanity-check tool for metrics.db (produced by collect_metrics.py).
Run this any time you want to see:
  - how many rows you have per VM / metric
  - the time range covered and whether there are big gaps
  - a plot of a couple of series so you can eyeball data quality

Usage:
    pip install pandas matplotlib
    python inspect_metrics.py
"""

import sqlite3
import pandas as pd
import matplotlib.pyplot as plt

DB_PATH = "metrics.db"


def load_data():
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM metrics", conn)
    conn.close()
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s")
    return df


def summary(df):
    print("=" * 70)
    print("ROW COUNTS PER VM / ITEM")
    print("=" * 70)
    counts = df.groupby(["vm_name", "item_key"]).size().reset_index(name="rows")
    counts = counts.sort_values(["vm_name", "item_key"])
    print(counts.to_string(index=False))

    print()
    print("=" * 70)
    print("TIME RANGE PER VM / ITEM (and estimated sampling interval)")
    print("=" * 70)
    for (vm, key), group in df.groupby(["vm_name", "item_key"]):
        times = group["datetime"].sort_values()
        span = times.iloc[-1] - times.iloc[0]
        if len(times) > 1:
            gaps = times.diff().dropna()
            median_gap = gaps.median()
            max_gap = gaps.max()
        else:
            median_gap = max_gap = pd.Timedelta(0)
        print(
            f"{vm:12s} {key:45s} n={len(times):4d} "
            f"span={str(span):>16s} median_gap={str(median_gap):>16s} "
            f"max_gap={str(max_gap):>16s}"
        )

    print()
    print("=" * 70)
    print("VALUE RANGES (sanity check for garbage/flatline values)")
    print("=" * 70)
    ranges = df.groupby(["vm_name", "item_key"])["value"].agg(["min", "max", "mean", "std"])
    print(ranges.to_string())


def plot_series(df, vm_name=None, item_key_substring="cpu"):
    """Plot one metric type across VMs to eyeball data quality."""
    subset = df[df["item_key"].str.contains(item_key_substring, case=False)]
    if vm_name:
        subset = subset[subset["vm_name"] == vm_name]

    if subset.empty:
        print(f"No data matching item_key containing '{item_key_substring}'")
        return

    fig, ax = plt.subplots(figsize=(12, 5))
    for (vm, key), group in subset.groupby(["vm_name", "item_key"]):
        group = group.sort_values("datetime")
        ax.plot(group["datetime"], group["value"], marker="o", markersize=3, label=f"{vm} / {key}")

    ax.set_title(f"Metrics containing '{item_key_substring}'")
    ax.set_xlabel("Time")
    ax.set_ylabel("Value")
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1))
    plt.tight_layout()
    out_path = f"plot_{item_key_substring}.png"
    plt.savefig(out_path, dpi=120)
    print(f"Saved plot to {out_path}")


def main():
    df = load_data()
    if df.empty:
        print("metrics.db has no rows yet. Let the collector run a bit longer.")
        return

    summary(df)

    # Plot a couple of useful views - adjust substrings to your key names
    plot_series(df, item_key_substring="cpu")
    plot_series(df, item_key_substring="memorypercent")


if __name__ == "__main__":
    main()