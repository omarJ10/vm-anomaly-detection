#!/usr/bin/env python3
"""
train_and_save_model.py

Trains the Isolation Forest on labeled_dataset.csv (same methodology
as train_anomaly_model.py) and saves everything the live Flask app
needs to score NEW data the same way:

  - model.joblib          the fitted IsolationForest
  - norm_stats.json        per-VM (mean, std) used for z-score features
  - static_eval.json       precision/recall/F1/confusion/per-scenario -
                            computed once here from the labeled dataset,
                            served as-is by the app (these don't change
                            live since they require injected ground truth)

Run this once after (re)building labeled_dataset.csv. The Flask app
(app.py) loads these artifacts and does NOT retrain on every request.

Usage:
    pip install scikit-learn pandas joblib
    python train_and_save_model.py
"""

import json
import joblib
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_score, recall_score, f1_score, confusion_matrix

from model_common import pivot_wide, compute_norm_stats, engineer_features, FEATURE_COLUMNS

INPUT_PATH = "labeled_dataset.csv"
CONTAMINATION = 0.017

# vm3's RamLeak/Combined events showed no real signal (broken Hyper-V
# memory driver - see project notes). Excluded from ground truth.
KNOWN_BAD_LABELS = [("vm3", "RamLeak"), ("vm3", "Combined")]


def main():
    df = pd.read_csv(INPUT_PATH)
    df["datetime"] = pd.to_datetime(df["datetime"])

    for vm, scenario in KNOWN_BAD_LABELS:
        mask = (df["vm_name"] == vm) & (df["anomaly_scenario"] == scenario)
        df.loc[mask, "anomaly"] = False
        df.loc[mask, "anomaly_scenario"] = None

    wide = pivot_wide(df)
    norm_stats = compute_norm_stats(wide)
    wide = engineer_features(wide, norm_stats)

    X = wide[FEATURE_COLUMNS].values
    normal_mask = ~wide["anomaly"].fillna(False)

    model = IsolationForest(n_estimators=200, contamination=CONTAMINATION, random_state=42)
    model.fit(X[normal_mask.values])

    y_true = wide["anomaly"].fillna(False).astype(bool)
    y_pred = model.predict(X) == -1

    precision = precision_score(y_true, y_pred, zero_division=0)
    recall = recall_score(y_true, y_pred, zero_division=0)
    f1 = f1_score(y_true, y_pred, zero_division=0)
    cm = confusion_matrix(y_true, y_pred)

    per_vm_recall = {}
    for vm, g in wide.groupby("vm_name"):
        vt = g["anomaly"].fillna(False).astype(bool)
        if vt.sum() > 0:
            vp = model.predict(g[FEATURE_COLUMNS].values) == -1
            per_vm_recall[vm] = round(recall_score(vt, vp, zero_division=0), 3)

    per_scenario_recall = {}
    anomalous = wide[wide["anomaly"].fillna(False)]
    for scenario, g in anomalous.groupby("anomaly_scenario"):
        vp = model.predict(g[FEATURE_COLUMNS].values) == -1
        per_scenario_recall[scenario] = round(vp.sum() / len(g), 3)

    joblib.dump(model, "model.joblib")
    with open("norm_stats.json", "w") as f:
        json.dump(norm_stats, f, indent=2)

    static_eval = {
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "confusion": {
            "tn": int(cm[0][0]), "fp": int(cm[0][1]),
            "fn": int(cm[1][0]), "tp": int(cm[1][1]),
        },
        "per_vm_recall": per_vm_recall,
        "per_scenario_recall": per_scenario_recall,
        "n_events": 16,
        "trained_rows": len(wide),
        "trained_anomalous_rows": int(y_true.sum()),
    }
    with open("static_eval.json", "w") as f:
        json.dump(static_eval, f, indent=2)

    print("Saved model.joblib, norm_stats.json, static_eval.json")
    print(f"Precision={precision:.3f} Recall={recall:.3f} F1={f1:.3f}")


if __name__ == "__main__":
    main()