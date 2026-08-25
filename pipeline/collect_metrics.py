#!/usr/bin/env python3
"""
collect_metrics.py

Pulls VM metrics (CPU, memory, storage, etc.) from the Zabbix API and
appends them to a local SQLite database, building a time-series dataset
over time.

Run this on a schedule (cron / Windows Task Scheduler) every 5-15 minutes.
Each run only pulls values newer than the last recorded timestamp per item,
so it's safe to run repeatedly without duplicating data.

------------------------------------------------------------------------
SETUP
------------------------------------------------------------------------
1. pip install requests
2. Fill in the CONFIG section below:
   - ZABBIX_URL: your Zabbix frontend URL, e.g. "http://localhost:8080"
   - AUTH: either API token (Zabbix 6.4+, recommended) or user/password
   - ITEM_KEYS: the Zabbix item *keys* you want to track (not the display
     names). Find these in Zabbix UI: Data collection > Hosts > Items,
     click an item, the "Key" field is what you need.
     Common ones for your dashboard columns:
       - system.cpu.util           (CPU %)
       - vm.memory.size[pused]     (Memory %)
       - vfs.fs.size[/,pused]      (Storage %)
     Adjust to match whatever keys your UserParameter scripts actually use.
------------------------------------------------------------------------
"""

import requests
import sqlite3
import time
from datetime import datetime, timezone

# ------------------------- CONFIG -------------------------------------
ZABBIX_URL = "http://localhost/api_jsonrpc.php"  # <-- adjust (frontend sur port 80)
API_TOKEN = ""          # <-- paste API token here if using token auth
ZABBIX_USER = "Admin"   # <-- fallback if not using a token
ZABBIX_PASS = "zabbix"        # <-- fallback if not using a token

DB_PATH = "metrics.db"

# The Zabbix item *keys* to pull, per your dashboard columns.
# You can list specific keys, or leave broad and filter by name substring.
ITEM_KEY_FILTERS = [
    "hyperv.vm.info",   # per-VM cpu/memory/memorypercent/memorygb/vcpu
    "system.cpu.util",  # host-level CPU
    "vm.memory.util",   # host-level memory %
    "vm.memory.size",   # host-level memory absolute
    "vfs.fs.size",       # storage
]

ITEM_KEY_EXCLUDE = [
    "perf_counter_en",  # noisy Windows perf counters, not useful for this
]

# How far back to backfill on the very first run (seconds). After that,
# each run only pulls new data since the last stored timestamp.
INITIAL_BACKFILL_SECONDS = 6 * 3600  # 6 hours
# ------------------------------------------------------------------------


def zbx_call(method, params, auth_token=None):
    payload = {
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1,
    }
    headers = {"Content-Type": "application/json-rpc"}
    # Zabbix 7.0+ : le jeton se passe via l'en-tete Authorization: Bearer,
    # plus dans le champ JSON "auth" (supprime depuis la 7.0).
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    resp = requests.post(
        ZABBIX_URL,
        json=payload,
        headers=headers,
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"Zabbix API error: {data['error']}")
    return data["result"]


def get_auth_token():
    """Return an auth token, using API_TOKEN directly if set, else login."""
    if API_TOKEN:
        return API_TOKEN
    return zbx_call(
        "user.login",
        {"username": ZABBIX_USER, "password": ZABBIX_PASS},
    )


def get_items(auth_token):
    """Fetch all monitored items across all hosts, with host name attached."""
    items = zbx_call(
        "item.get",
        {
            "output": ["itemid", "key_", "name", "value_type"],
            "selectHosts": ["host"],
            "monitored": True,
        },
        auth_token,
    )
    filtered = []
    for it in items:
        key = it["key_"].lower()
        if any(f in key for f in ITEM_KEY_FILTERS) and not any(
            x in key for x in ITEM_KEY_EXCLUDE
        ):
            filtered.append(it)
    return filtered


def init_db(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS metrics (
            vm_name TEXT NOT NULL,
            item_key TEXT NOT NULL,
            item_name TEXT,
            timestamp INTEGER NOT NULL,
            value REAL,
            PRIMARY KEY (vm_name, item_key, timestamp)
        )
        """
    )
    conn.commit()


def last_timestamp(conn, vm_name, item_key):
    cur = conn.execute(
        "SELECT MAX(timestamp) FROM metrics WHERE vm_name=? AND item_key=?",
        (vm_name, item_key),
    )
    row = cur.fetchone()
    return row[0] if row and row[0] else None


def fetch_history(auth_token, item, time_from):
    # value_type: 0/3 = float/uint numeric history tables in Zabbix
    value_type = int(item["value_type"])
    if value_type not in (0, 3):
        return []  # skip non-numeric items (text/log)

    result = zbx_call(
        "history.get",
        {
            "output": "extend",
            "history": value_type,
            "itemids": item["itemid"],
            "time_from": time_from,
            "sortfield": "clock",
            "sortorder": "ASC",
        },
        auth_token,
    )
    return result


def main():
    auth_token = get_auth_token()
    items = get_items(auth_token)
    print(f"Tracking {len(items)} matching items")

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    now = int(time.time())
    total_inserted = 0

    for item in items:
        vm_name = item["hosts"][0]["host"] if item.get("hosts") else "unknown"
        item_key = item["key_"]
        item_name = item.get("name", "")

        last_ts = last_timestamp(conn, vm_name, item_key)
        time_from = last_ts + 1 if last_ts else now - INITIAL_BACKFILL_SECONDS

        history = fetch_history(auth_token, item, time_from)
        rows = [
            (vm_name, item_key, item_name, int(h["clock"]), float(h["value"]))
            for h in history
        ]
        if rows:
            conn.executemany(
                "INSERT OR IGNORE INTO metrics "
                "(vm_name, item_key, item_name, timestamp, value) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
            total_inserted += len(rows)
            print(f"  {vm_name} / {item_key}: +{len(rows)} rows")

    conn.close()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{ts}] Done. Inserted {total_inserted} new rows total into {DB_PATH}")


if __name__ == "__main__":
    main()