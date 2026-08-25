#!/usr/bin/env python3
"""
app.py

Flask app that serves the live monitoring dashboard.

Run this in the same folder as metrics.db, model.joblib, norm_stats.json
and static_eval.json (i.e. C:\\Users\\jalle\\Desktop\\Delice).

  GET /              serves dashboard.html
  GET /api/data      reads metrics.db fresh, scores the last N hours
                      with the saved model, computes live availability,
                      merges with the static (pre-computed) evaluation
                      metrics, returns one JSON payload

Usage:
    pip install flask scikit-learn pandas joblib
    python app.py
Then open http://localhost:5000 in a browser.
"""

import json
import sqlite3
import time

import joblib
import pandas as pd
from flask import Flask, jsonify, send_from_directory

from model_common import pivot_wide, engineer_features, FEATURE_COLUMNS, STATE_ITEM_KEY

DB_PATH = "metrics.db"
LOOKBACK_HOURS = 24 * 60  # how much history the live view shows (~60 days, generous for demo)
REFRESH_SECONDS = 30  # how often the dashboard's JS should re-fetch

app = Flask(__name__, static_folder=".", static_url_path="")

print("Loading model artifacts...")
model = joblib.load("model.joblib")
with open("norm_stats.json") as f:
    norm_stats = json.load(f)
with open("static_eval.json") as f:
    static_eval = json.load(f)
print("Ready.")


def load_recent_metrics():
    conn = sqlite3.connect(DB_PATH)
    cutoff = int(time.time()) - LOOKBACK_HOURS * 3600
    df = pd.read_sql_query(
        "SELECT * FROM metrics WHERE timestamp >= ?", conn, params=(cutoff,)
    )
    conn.close()
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s")
    return df


def compute_availability(df):
    state_df = df[(df["item_key"] == STATE_ITEM_KEY) & (df["vm_name"] != "Windows-Host")]
    result = {}
    for vm, g in state_df.groupby("vm_name"):
        total = len(g)
        up = (g["value"] == 1).sum()
        result[vm] = {
            "pct": round(100 * up / total, 2) if total else 0.0,
            "samples": int(total),
            "up_samples": int(up),
        }
    if not state_df.empty:
        total_all = len(state_df)
        up_all = (state_df["value"] == 1).sum()
        overall = round(100 * up_all / total_all, 2) if total_all else 0.0
    else:
        overall = 0.0
    return result, overall


def score_live(df):
    wide = pivot_wide(df, anomaly_col_present=False)
    if wide.empty:
        return {}
    wide = engineer_features(wide, norm_stats)
    X = wide[FEATURE_COLUMNS].values
    wide["predicted_anomaly"] = model.predict(X) == -1

    series = {}
    for vm, g in wide.groupby("vm_name"):
        g = g.sort_values("datetime")
        series[vm] = {
            "t": ((g["datetime"] - pd.Timestamp("1970-01-01")) / pd.Timedelta("1ms")).astype("int64").tolist(),
            "cpu": g["cpu"].round(2).tolist(),
            "mem": g["memorypercent"].round(2).tolist(),
            "pred_anom": g["predicted_anomaly"].astype(bool).tolist(),
        }
    return series


@app.route("/")
def index():
    return send_from_directory(".", "dashboard.html")


@app.route("/api/data")
def api_data():
    df = load_recent_metrics()

    availability_detail, availability_overall = compute_availability(df)
    availability = {vm: d["pct"] for vm, d in availability_detail.items()}
    availability["overall"] = availability_overall

    series = score_live(df)

    payload = {
        "series": series,
        "metrics": {
            **static_eval,
            "availability": availability,
            "availability_detail": availability_detail,
            "period_start": df["datetime"].min().strftime("%Y-%m-%d") if not df.empty else "",
            "period_end": df["datetime"].max().strftime("%Y-%m-%d") if not df.empty else "",
            "last_refreshed": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "refresh_seconds": REFRESH_SECONDS,
    }
    return jsonify(payload)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)