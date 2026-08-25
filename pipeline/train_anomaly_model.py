#!/usr/bin/env python3
"""
train_anomaly_model.py

Trains an Isolation Forest anomaly detector on VM telemetry, using the
labeled dataset (metrics.db + anomalies_log.csv, joined by
build_labeled_dataset.py) purely for EVALUATION - the model itself is
trained unsupervised, only on rows labeled "normal".

Steps:
  1. Load labeled_dataset.csv
  2. Correct known-bad labels (vm3's RamLeak/Combined events showed no
     real signal due to a broken Hyper-V memory-reporting driver -
     see conversation history - so those are relabeled to normal
     rather than treated as ground-truth anomalies)
  3. Pivot from long format (one row per metric per timestamp) to wide
     format (one row per vm+timestamp, one column per metric)
  4. Engineer rolling features (5-min rolling mean/std) so gradual
     anomalies like RAM leaks are detectable, not just sharp spikes
  5. Train Isolation Forest on normal-only rows
  6. Score ALL rows, evaluate against true labels: precision/recall/F1
  7. Save a plot showing flagged points vs. true anomaly windows

Usage:
    pip install scikit-learn pandas matplotlib
    python train_anomaly_model.py
"""

import pandas as pd
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_score, recall_score, f1_score, confusion_matrix
import matplotlib.pyplot as plt

INPUT_PATH = "labeled_dataset.csv"

# vm3's RamLeak/Combined events never produced real signal - a broken
# Hyper-V integration driver meant memorypercent was frozen at 10.29%
# the whole time, so these "anomalies" are actually just normal frozen
# readings mislabeled by timestamp overlap. Excluded from ground truth.
KNOWN_BAD_LABELS = [
    ("vm3", "RamLeak"),
    ("vm3", "Combined"),
]

# Which raw metrics to build features from
FEATURE_ITEM_KEYS = {
    "cpu": "hyperv.vm.info[{HOST.HOST},cpu]",
    "memorypercent": "hyperv.vm.info[{HOST.HOST},memorypercent]",
}

ROLLING_WINDOW = 5  # samples (~5 min at 1-min sampling)
CONTAMINATION = 0.017  # matches actual observed anomaly rate in labeled data


def load_and_clean(path):
    df = pd.read_csv(path)
    df["datetime"] = pd.to_datetime(df["datetime"])

    # Correct known-bad labels
    for vm, scenario in KNOWN_BAD_LABELS:
        mask = (df["vm_name"] == vm) & (df["anomaly_scenario"] == scenario)
        df.loc[mask, "anomaly"] = False
        df.loc[mask, "anomaly_scenario"] = None

    return df


def pivot_wide(df):
    """One row per (vm_name, timestamp), one column per metric."""
    frames = []
    for feature_name, item_key in FEATURE_ITEM_KEYS.items():
        sub = df[df["item_key"] == item_key][["vm_name", "datetime", "value"]].copy()
        sub = sub.rename(columns={"value": feature_name})
        frames.append(sub.set_index(["vm_name", "datetime"]))

    wide = pd.concat(frames, axis=1, join="outer").reset_index()

    # Anomaly label: True if ANY item at that (vm, timestamp) was labeled True
    label = (
        df.groupby(["vm_name", "datetime"])
        .agg(anomaly=("anomaly", "any"), anomaly_scenario=("anomaly_scenario", "first"))
        .reset_index()
    )
    wide = wide.merge(label, on=["vm_name", "datetime"], how="left")
    wide = wide.sort_values(["vm_name", "datetime"]).reset_index(drop=True)
    return wide


def engineer_features(wide):
    out = []
    for vm, g in wide.groupby("vm_name"):
        g = g.sort_values("datetime").copy()
        for feat in FEATURE_ITEM_KEYS.keys():
            g[feat] = g[feat].ffill().fillna(0)
            g[f"{feat}_roll_mean"] = g[feat].rolling(ROLLING_WINDOW, min_periods=1).mean()
            g[f"{feat}_roll_std"] = g[feat].rolling(ROLLING_WINDOW, min_periods=1).std().fillna(0)
            g[f"{feat}_dev_from_roll"] = g[feat] - g[f"{feat}_roll_mean"]
            # rate of change vs previous sample - catches gradual ramps/leaks
            g[f"{feat}_diff"] = g[feat].diff().fillna(0)

            # per-VM z-score, fit on NORMAL rows only (avoid leaking
            # anomaly magnitude into the normalization stats)
            normal_vals = g.loc[~g["anomaly"].fillna(False), feat]
            mu, sigma = normal_vals.mean(), normal_vals.std()
            sigma = sigma if sigma > 1e-6 else 1.0
            g[f"{feat}_zscore"] = (g[feat] - mu) / sigma
        out.append(g)
    return pd.concat(out).sort_values(["vm_name", "datetime"]).reset_index(drop=True)


def get_feature_columns():
    cols = []
    for feat in FEATURE_ITEM_KEYS.keys():
        cols += [f"{feat}_zscore", f"{feat}_roll_std", f"{feat}_dev_from_roll", f"{feat}_diff"]
    return cols


def main():
    df = load_and_clean(INPUT_PATH)
    wide = pivot_wide(df)
    wide = engineer_features(wide)

    feature_cols = get_feature_columns()
    X = wide[feature_cols].values

    print(f"Dataset: {len(wide)} rows, {wide['anomaly'].sum()} labeled anomalous")
    print(f"Features used: {feature_cols}")
    print()

    # Train on normal-only rows (unsupervised - labels not used in fitting)
    normal_mask = ~wide["anomaly"].fillna(False)
    X_train = X[normal_mask.values]

    model = IsolationForest(
        n_estimators=200,
        contamination=CONTAMINATION,
        random_state=42,
    )
    model.fit(X_train)

    # Score all rows
    wide["anomaly_score"] = -model.decision_function(X)  # higher = more anomalous
    wide["predicted_anomaly"] = model.predict(X) == -1  # -1 = outlier

    # Evaluate against ground truth
    y_true = wide["anomaly"].fillna(False).astype(bool)
    y_pred = wide["predicted_anomaly"]

    precision = precision_score(y_true, y_pred, zero_division=0)
    recall = recall_score(y_true, y_pred, zero_division=0)
    f1 = f1_score(y_true, y_pred, zero_division=0)
    cm = confusion_matrix(y_true, y_pred)

    print("=" * 60)
    print("EVALUATION (against labeled injected anomalies)")
    print("=" * 60)
    print(f"Precision: {precision:.3f}  (of flagged rows, how many were real anomalies)")
    print(f"Recall:    {recall:.3f}  (of real anomalies, how many were flagged)")
    print(f"F1:        {f1:.3f}")
    print()
    print("Confusion matrix:")
    print(f"                 predicted normal   predicted anomaly")
    print(f"  actual normal      {cm[0][0]:8d}          {cm[0][1]:8d}")
    print(f"  actual anomaly     {cm[1][0]:8d}          {cm[1][1]:8d}")
    print()

    # Per-VM breakdown
    print("Per-VM recall (did we catch each VM's injected events?):")
    for vm, g in wide.groupby("vm_name"):
        vm_true = g["anomaly"].fillna(False).astype(bool)
        vm_pred = g["predicted_anomaly"]
        if vm_true.sum() > 0:
            vm_recall = recall_score(vm_true, vm_pred, zero_division=0)
            print(f"  {vm:10s} {vm_true.sum():3d} true anomalies, recall={vm_recall:.3f}")
        else:
            print(f"  {vm:10s} no labeled anomalies")

    print()
    print("Per-scenario recall (which anomaly TYPES are hardest to catch?):")
    for scenario, g in wide[wide["anomaly"].fillna(False)].groupby("anomaly_scenario"):
        caught = g["predicted_anomaly"].sum()
        total = len(g)
        print(f"  {scenario:15s} {caught:3d}/{total:3d} rows caught  (recall={caught/total:.3f})")

    # Plot: cpu value over time, colored by true label vs model flag
    fig, axes = plt.subplots(len(wide["vm_name"].unique()), 1, figsize=(14, 4 * wide["vm_name"].nunique()), sharex=False)
    if wide["vm_name"].nunique() == 1:
        axes = [axes]
    for ax, (vm, g) in zip(axes, wide.groupby("vm_name")):
        g = g.sort_values("datetime")
        ax.plot(g["datetime"], g["cpu"], color="lightgray", label="CPU%", linewidth=1)
        true_anom = g[g["anomaly"].fillna(False)]
        pred_anom = g[g["predicted_anomaly"]]
        ax.scatter(true_anom["datetime"], true_anom["cpu"], color="red", marker="x", s=40, label="true anomaly", zorder=5)
        ax.scatter(pred_anom["datetime"], pred_anom["cpu"], facecolors="none", edgecolors="blue", s=80, label="model flagged", zorder=4)
        ax.set_title(f"{vm} - CPU% with true vs predicted anomalies")
        ax.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig("model_evaluation.png", dpi=120)
    print("\nSaved evaluation plot to model_evaluation.png")

    wide.to_csv("scored_dataset.csv", index=False)
    print("Saved full scored dataset to scored_dataset.csv")


if __name__ == "__main__":
    main()