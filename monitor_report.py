"""Report this workflow run to the bots monitor (Google Apps Script web app).

Secrets (GitHub Actions): MONITOR_URL, MONITOR_TOKEN. Never fails the workflow: any problem is only printed.
Usage:  python monitor_report.py            after the daily scan (reads STEP_OUTCOME and the data files)
        python monitor_report.py send_failed   when the 20:00 send workflow failed
Optional env: MONITOR_BOT_ID (default flight-tracker), MONITOR_TODAY (YYYY-MM-DD, for tests only),
PREV_PENDING_PATH (copy of pending.json taken before the scan).
"""
import json
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IL = ZoneInfo("Asia/Jerusalem")
LOOKBACK_DAYS = 7


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def post(payload):
    url, token = os.environ.get("MONITOR_URL", ""), os.environ.get("MONITOR_TOKEN", "")
    if not url or not token:
        print("monitor: MONITOR_URL / MONITOR_TOKEN not set, skipping")
        return
    body = json.dumps(dict(payload, token=token)).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # Apps Script answers with a 302 that urllib follows
            print("monitor:", resp.read().decode("utf-8")[:120])
    except Exception as e:  # noqa: BLE001 - monitoring must never break the run
        print("monitor: report failed:", type(e).__name__)


def scan_report():
    bot = os.environ.get("MONITOR_BOT_ID", "flight-tracker")
    outcome = os.environ.get("STEP_OUTCOME", "success")
    if outcome != "success":
        post({"bot_id": bot, "status": "ERROR", "error": f"scan step {outcome}", "sample": "scan"})
        return
    today = os.environ.get("MONITOR_TODAY") or datetime.now(IL).date().isoformat()
    cfg, history = load("config.json", {}), load("history.json", {})
    names = [d.get("name") for d in cfg.get("destinations", []) if d.get("name")]
    day = history.get(today)
    flags = []
    if day is None:
        flags.append("no_history_for_today (partial or stopped scan)")
        day = {}
    recent = [history.get((date.fromisoformat(today) - timedelta(days=i)).isoformat(), {}) for i in range(1, LOOKBACK_DAYS + 1)]
    lost = [n for n in names if n not in day and any(n in r for r in recent)]
    if lost and history.get(today) is not None:
        flags.append("lost_price_today: " + ", ".join(lost))
    prev = load(os.environ.get("PREV_PENDING_PATH", "/tmp/prev_pending.json"), None)
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    if prev and prev.get("date") == yesterday and not prev.get("sent"):
        flags.append("yesterdays_report_not_sent")
    priced = sum(1 for n in names if n in day)
    post({"bot_id": bot, "status": "WARN" if flags else "OK", "actions": priced, "flags": flags,
          "sample": f"scan {priced}/{len(names)} destinations"})


def send_failed():
    bot = os.environ.get("MONITOR_BOT_ID", "flight-tracker")
    post({"bot_id": bot, "status": "ERROR", "error": "send workflow failed", "sample": "send"})


if __name__ == "__main__":
    try:
        send_failed() if "send_failed" in sys.argv[1:] else scan_report()
    except Exception as e:  # noqa: BLE001
        print("monitor: unexpected", type(e).__name__, e)
