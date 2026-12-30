#!/usr/bin/env python3
"""24h push-window expiry reminder (production graft).

Run about once a minute (e.g. from the watchdog hook). If the
owner's last inbound WeChat message is 23-24h old and this window
has not been reminded yet, send one reminder through the shim.
If 9 consecutive pushes already went out, do not spend another:
print NEED_MAIN_CHAT_REMINDER and exit 5 so the hook can wake
the main chat instead. See docs/wechat-rules.md.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ILINK_HOME = Path(os.environ.get("ILINK_HOME", SCRIPT_DIR.parent.parent))
DATA = Path(os.environ.get("ILINK_DATA_DIR", ILINK_HOME / "data"))
STATE = DATA / "keepalive-window.json"
LEAD = int(os.environ.get("WX_EXPIRY_LEAD_SECONDS", "3600"))
WINDOW = 24 * 3600
TEXT = "微信推送窗口快到期了。（请24h内回复我一次，不然微信推送会暂停）"


def main():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return 0
    last = state.get("last_inbound_at") or state.get("last_keepalive_ts")
    if not last:
        return 0
    now = float(os.environ.get("WX_NOW", time.time()))
    age = now - float(last)
    if age < WINDOW - LEAD or age >= WINDOW:
        return 0
    if state.get("expiry_reminded_for_window_start") == last:
        return 0
    used = int(state.get("consecutive_outbound",
                         state.get("proactive_used", 0)) or 0)
    if used >= 9:
        print("NEED_MAIN_CHAT_REMINDER")
        return 5
    try:
        owner = json.loads((DATA / "owner.json").read_text(encoding="utf-8"))
        to = owner.get("owner_id") or (owner.get("owner_ids") or [None])[0]
    except Exception:
        to = None
    if not to:
        return 0
    shim = os.environ.get("WX_SEND_SHIM", str(SCRIPT_DIR / "wx-send-shim.sh"))
    proc = subprocess.run(["bash", shim, "send", "--binding", "muse",
                           "--to", to, "--text", "-"],
                          input=TEXT, capture_output=True, text=True,
                          timeout=120)
    if proc.returncode != 0:
        print(f"expiry reminder failed rc={proc.returncode}", file=sys.stderr)
        return 0  # shim already logged; do not spam retries every minute
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        state = {}
    state["expiry_reminded_for_window_start"] = last
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE)
    print("expiry-reminded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
