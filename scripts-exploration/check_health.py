#!/usr/bin/env python3
"""
check_health.py

Quick health check for the Zabbix metrics collector pipeline.
Run this any time you want a fast yes/no answer: "is it working right now?"

Usage:
    python check_health.py
"""

import sqlite3
import time
from datetime import datetime

DB_PATH = "metrics.db"

# If the most recent row is older than this, something's wrong.
STALE_THRESHOLD_MINUTES = 15


def main():
    conn = sqlite3.connect(DB_PATH)

    # 1. Overall freshness
    last_ts = conn.execute("SELECT MAX(timestamp) FROM metrics").fetchone()[0]
    if last_ts is None:
        print("No data at all in metrics.db yet.")
        return

    age_minutes = (time.time() - last_ts) / 60
    last_dt = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M:%S")

    print("=" * 60)
    print("COLLECTOR HEALTH CHECK")
    print("=" * 60)
    print(f"Last row written : {last_dt}  ({age_minutes:.1f} min ago)")

    if age_minutes <= STALE_THRESHOLD_MINUTES:
        print("Status           : HEALTHY - actively collecting")
    else:
        print(f"Status           : STALE - no new data in {age_minutes:.0f} min!")
        print("                   Check Task Scheduler (is it Running/Ready?")
        print("                   is the PC awake? did it error out?)")

    # 2. Total row count
    total = conn.execute("SELECT COUNT(*) FROM metrics").fetchone()[0]
    print(f"Total rows       : {total}")

    # 3. Per-VM freshness - catches "collector runs but one VM stopped reporting"
    print()
    print("Per-VM last-seen:")
    rows = conn.execute(
        "SELECT vm_name, MAX(timestamp) FROM metrics GROUP BY vm_name ORDER BY vm_name"
    ).fetchall()
    for vm_name, ts in rows:
        age = (time.time() - ts) / 60
        flag = "OK" if age <= STALE_THRESHOLD_MINUTES else "STALE"
        print(f"  {vm_name:15s} last seen {age:6.1f} min ago  [{flag}]")

    conn.close()


if __name__ == "__main__":
    main()