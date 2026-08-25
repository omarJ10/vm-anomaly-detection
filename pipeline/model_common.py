"""
model_common.py

Shared feature engineering + constants used by both:
  - train_and_save_model.py (fits and saves the model)
  - app.py (Flask app that scores live data with the saved model)

Keeping this logic in one place guarantees the live app computes
features EXACTLY the way the model was trained - a common source of
subtle bugs in "static script trained, live app diverges" setups.
"""

import pandas as pd

FEATURE_ITEM_KEYS = {
    "cpu": "hyperv.vm.info[{HOST.HOST},cpu]",
    "memorypercent": "hyperv.vm.info[{HOST.HOST},memorypercent]",
}

STATE_ITEM_KEY = "hyperv.vm.info[{HOST.HOST},state]"

FEATURE_COLUMNS = []
for _feat in FEATURE_ITEM_KEYS:
    FEATURE_COLUMNS += [_feat, f"{_feat}_zscore", f"{_feat}_diff"]


def pivot_wide(df_long, anomaly_col_present=True):
    """Long format (one row per metric per timestamp) -> wide format
    (one row per vm+timestamp, one column per metric)."""
    frames = []
    for feat, key in FEATURE_ITEM_KEYS.items():
        sub = df_long[df_long["item_key"] == key][["vm_name", "datetime", "value"]].copy()
        sub = sub.rename(columns={"value": feat})
        frames.append(sub.set_index(["vm_name", "datetime"]))
    wide = pd.concat(frames, axis=1, join="outer").reset_index()

    if anomaly_col_present and "anomaly" in df_long.columns:
        label = (
            df_long.groupby(["vm_name", "datetime"])
            .agg(anomaly=("anomaly", "any"), anomaly_scenario=("anomaly_scenario", "first"))
            .reset_index()
        )
        wide = wide.merge(label, on=["vm_name", "datetime"], how="left")
    else:
        wide["anomaly"] = False
        wide["anomaly_scenario"] = None

    wide = wide[wide["vm_name"] != "Windows-Host"]
    wide = wide.sort_values(["vm_name", "datetime"]).reset_index(drop=True)
    return wide


def compute_norm_stats(wide):
    """Per-VM (mean, std) for each feature, computed on normal rows only.
    Returns a dict: {vm_name: {feat: (mu, sigma)}}"""
    stats = {}
    for vm, g in wide.groupby("vm_name"):
        normal = g.loc[~g["anomaly"].fillna(False)]
        stats[vm] = {}
        for feat in FEATURE_ITEM_KEYS:
            mu = normal[feat].mean()
            sigma = normal[feat].std()
            sigma = sigma if pd.notna(sigma) and sigma > 1e-6 else 1.0
            mu = mu if pd.notna(mu) else 0.0
            stats[vm][feat] = (float(mu), float(sigma))
    return stats


def engineer_features(wide, norm_stats):
    """Apply diff + per-VM zscore using PRE-COMPUTED norm_stats (from
    training) rather than recomputing per call - so live scoring uses
    a stable, consistent baseline instead of drifting each request."""
    out = []
    for vm, g in wide.groupby("vm_name"):
        g = g.sort_values("datetime").copy()
        vm_stats = norm_stats.get(vm, {})
        for feat in FEATURE_ITEM_KEYS:
            g[feat] = g[feat].ffill().fillna(0)
            g[f"{feat}_diff"] = g[feat].diff().fillna(0)
            mu, sigma = vm_stats.get(feat, (0.0, 1.0))
            g[f"{feat}_zscore"] = (g[feat] - mu) / sigma
        out.append(g)
    return pd.concat(out).sort_values(["vm_name", "datetime"]).reset_index(drop=True)