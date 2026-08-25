#!/usr/bin/env python3
"""
build_labeled_dataset.py

Joins metrics.db (continuous telemetry) with anomalies_log.csv (labeled
injection events) to produce a single labeled dataset ready for anomaly
detection modeling.

For every metric row, marks anomaly=True if its vm_name matches an
injected event AND its timestamp falls within [start_time, end_time]
for that event. Everything else is anomaly=False (assumed normal).

Also drops known-junk rows:
  - Windows-Host rows using the {HOST.HOST} macro (always 0, config bug)
  - throwaway log entries with duration < 5s (failed/test injection runs)

Usage:
    pip install pandas
    python build_labeled_dataset.py
Outputs:
    labeled_dataset.csv
"""

import sqlite3
import pandas as pd

DB_PATH = "metrics.db"
LOG_PATH = "anomalies_log.csv"
OUTPUT_PATH = "labeled_dataset.csv"

MIN_EVENT_DURATION_SECONDS = 5  # filter out throwaway/failed test runs


def load_metrics():
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM metrics", conn)
    conn.close()
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s")

    # Drop the known-broken Windows-Host {HOST.HOST} items (always 0,
    # config bug - see conversation history: template misapplied)
    is_broken = (df["vm_name"] == "Windows-Host") & (
        df["item_key"].str.contains(r"\{HOST\.HOST\}", regex=True)
    )
    df = df[~is_broken].copy()
    return df


def load_events():
    # The CSV was written without quoting, so target_intensity values
    # containing a comma (e.g. "90-100% CPU, 8 workers") shift the
    # remaining fields. Re-parse manually: first 6 fields are fixed,
    # everything after the 6th comma is target_intensity.
    with open(LOG_PATH, encoding="utf-8-sig") as f:
        lines = [l.rstrip("\r\n") for l in f if l.strip()]

    header = [h.strip() for h in lines[0].split(",")[:6]] + ["target_intensity"]
    rows = []
    for line in lines[1:]:
        parts = line.split(",")
        fixed = parts[:6]
        rest = ",".join(parts[6:]).strip()
        rows.append(fixed + [rest])

    events = pd.DataFrame(rows, columns=header)
    events["start_time"] = pd.to_datetime(events["start_time"])
    events["end_time"] = pd.to_datetime(events["end_time"])
    events["duration_seconds"] = pd.to_numeric(events["duration_seconds"])
    events = events[events["duration_seconds"] >= MIN_EVENT_DURATION_SECONDS].copy()
    return events


def auto_align_events(metrics_df, events_df):
    """
    The logger's local-time timestamps don't always match metrics.db's
    UTC timestamps (machine clock/timezone drift across sessions).
    For each event, search a wide window around the logged time for
    where the VM's signal actually spikes, and shift the event's
    start/end times by whatever offset lines up best.

    Uses CPU for Cpu*/Combined scenarios, memory% for Ram* scenarios -
    searching the wrong metric produces noise-driven false offsets.
    """
    candidate_offsets_hours = [-3, -2, -1, 0, 1, 2, 3]
    cpu_items = metrics_df[metrics_df["item_key"].str.contains("cpu", case=False)]
    mem_items = metrics_df[metrics_df["item_key"].str.contains("memorypercent", case=False)]

    aligned_starts = []
    aligned_ends = []
    detected_offsets = []

    for _, ev in events_df.iterrows():
        source = mem_items if ev["scenario"].startswith("Ram") else cpu_items
        vm_signal = source[source["vm_name"] == ev["vm_name"]].copy()
        baseline = vm_signal["value"].median()

        best_offset = 0
        best_score = -1
        for off in candidate_offsets_hours:
            shifted_start = ev["start_time"] + pd.Timedelta(hours=off)
            shifted_end = ev["end_time"] + pd.Timedelta(hours=off)
            window = vm_signal[
                (vm_signal["datetime"] >= shifted_start - pd.Timedelta(minutes=1))
                & (vm_signal["datetime"] <= shifted_end + pd.Timedelta(minutes=1))
            ]
            score = (window["value"] - baseline).clip(lower=0).sum()
            if score > best_score:
                best_score = score
                best_offset = off

        aligned_starts.append(ev["start_time"] + pd.Timedelta(hours=best_offset))
        aligned_ends.append(ev["end_time"] + pd.Timedelta(hours=best_offset))
        detected_offsets.append(best_offset)

    events_df = events_df.copy()
    events_df["start_time"] = aligned_starts
    events_df["end_time"] = aligned_ends
    events_df["detected_offset_hours"] = detected_offsets
    return events_df


def label_rows(metrics_df, events_df):
    metrics_df["anomaly"] = False
    metrics_df["anomaly_scenario"] = None

    for _, ev in events_df.iterrows():
        mask = (
            (metrics_df["vm_name"] == ev["vm_name"])
            & (metrics_df["datetime"] >= ev["start_time"])
            & (metrics_df["datetime"] <= ev["end_time"])
        )
        metrics_df.loc[mask, "anomaly"] = True
        metrics_df.loc[mask, "anomaly_scenario"] = ev["scenario"]

    return metrics_df


def main():
    metrics_df = load_metrics()
    events_df = load_events()

    print(f"Loaded {len(metrics_df)} metric rows (after dropping known-broken items)")
    print(f"Loaded {len(events_df)} valid anomaly events (duration >= {MIN_EVENT_DURATION_SECONDS}s)")
    print()
    print("Events used for labeling:")
    print(events_df[["vm_name", "scenario", "start_time", "end_time", "duration_seconds"]].to_string(index=False))

    events_df = auto_align_events(metrics_df, events_df)
    print()
    print("Auto-detected timezone offsets (hours) per event:")
    print(events_df[["vm_name", "scenario", "start_time", "end_time", "detected_offset_hours"]].to_string(index=False))

    labeled = label_rows(metrics_df, events_df)

    n_anomaly = labeled["anomaly"].sum()
    n_total = len(labeled)
    print()
    print(f"Labeled {n_anomaly} / {n_total} rows as anomalous ({100*n_anomaly/n_total:.2f}%)")
    print()
    print("Breakdown by VM and anomaly status:")
    print(labeled.groupby(["vm_name", "anomaly"]).size().unstack(fill_value=0))

    labeled.to_csv(OUTPUT_PATH, index=False)
    print(f"\nSaved labeled dataset to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()