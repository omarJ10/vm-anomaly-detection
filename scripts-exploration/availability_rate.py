#!/usr/bin/env python3
"""
availability_rate.py

Computes VM availability (taux de disponibilite) from the "state"
metric already being collected by collect_metrics.py.

state = 1 means the VM was reported Running at that sample time,
state = 0 means it was reported off/stopped. Availability is simply
the percentage of samples where state == 1, per VM and overall.

Also reports the longest downtime streak per VM (useful context: a
VM that's "95% available" made up of one long outage reads very
differently from the same 95% made up of many short blips).

Usage:
    pip install pandas
    python availability_rate.py

Outputs:
    Prints a summary table to the console
    Saves availability_rate.csv with per-VM and overall numbers
"""

import sqlite3
import pandas as pd

DB_PATH = "metrics.db"
OUTPUT_PATH = "availability_rate.csv"

STATE_ITEM_KEY = "hyperv.vm.info[{HOST.HOST},state]"


def load_state_data():
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(
        "SELECT * FROM metrics WHERE item_key = ?",
        conn,
        params=(STATE_ITEM_KEY,),
    )
    conn.close()
    if df.empty:
        raise SystemExit(
            f"No rows found for item_key='{STATE_ITEM_KEY}'. "
            "Check the exact key name in your metrics.db (it may differ - "
            "run inspect_metrics.py and look for the 'state' item)."
        )
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s")
    # Windows-Host's {HOST.HOST} items are a known config bug (template
    # misapplied - {HOST.HOST} resolves to "Windows-Host" which isn't a
    # real VM, so Get-VM finds nothing and always returns 0/off).
    # Exclude it - this script is about VM availability, not the host.
    df = df[df["vm_name"] != "Windows-Host"]
    df = df.sort_values(["vm_name", "datetime"])
    return df


def longest_downtime_streak(vm_df):
    """Longest consecutive run of state==0, measured in minutes of coverage."""
    down = (vm_df["value"] == 0).astype(int)
    # identify consecutive groups of downtime
    group_id = (down != down.shift()).cumsum()
    streaks = vm_df.groupby(group_id)["datetime"].agg(["min", "max", "count"])
    streaks["is_down"] = down.groupby(group_id).first().values
    down_streaks = streaks[streaks["is_down"] == 1]

    if down_streaks.empty:
        return 0.0, None, None

    longest = down_streaks.loc[down_streaks["count"].idxmax()]
    duration_minutes = (longest["max"] - longest["min"]).total_seconds() / 60
    return duration_minutes, longest["min"], longest["max"]


def main():
    df = load_state_data()

    print("=" * 70)
    print("VM AVAILABILITY RATE (taux de disponibilite)")
    print("=" * 70)

    overall_start = df["datetime"].min()
    overall_end = df["datetime"].max()
    print(f"Period covered: {overall_start} to {overall_end}")
    print()

    results = []
    for vm, g in df.groupby("vm_name"):
        total = len(g)
        up = (g["value"] == 1).sum()
        availability_pct = 100 * up / total if total > 0 else 0.0
        down_minutes, down_start, down_end = longest_downtime_streak(g)

        results.append({
            "vm_name": vm,
            "samples": total,
            "up_samples": up,
            "availability_pct": round(availability_pct, 3),
            "longest_downtime_minutes": round(down_minutes, 1),
            "longest_downtime_start": down_start,
            "longest_downtime_end": down_end,
        })

        print(f"{vm:10s} availability: {availability_pct:6.2f}%  "
              f"({up}/{total} samples up)")
        if down_minutes > 0:
            print(f"           longest downtime: {down_minutes:.1f} min "
                  f"({down_start} -> {down_end})")
        else:
            print(f"           no downtime observed")
        print()

    # Overall availability across all VMs combined
    total_all = len(df)
    up_all = (df["value"] == 1).sum()
    overall_pct = 100 * up_all / total_all if total_all > 0 else 0.0

    print("-" * 70)
    print(f"{'OVERALL':10s} availability: {overall_pct:6.2f}%  "
          f"({up_all}/{total_all} samples up, across all VMs)")
    print("-" * 70)

    results_df = pd.DataFrame(results)
    results_df.loc[len(results_df)] = {
        "vm_name": "OVERALL",
        "samples": total_all,
        "up_samples": up_all,
        "availability_pct": round(overall_pct, 3),
        "longest_downtime_minutes": None,
        "longest_downtime_start": None,
        "longest_downtime_end": None,
    }
    results_df.to_csv(OUTPUT_PATH, index=False)
    print(f"\nSaved full breakdown to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()