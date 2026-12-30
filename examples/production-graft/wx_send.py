#!/usr/bin/env python3
"""Unified proactive-send layer for the production graft.

Push-window rules (see docs/wechat-rules.md):
- The iLink context_token window is roughly 24h from the owner's
  last inbound message, with roughly 10 outbound messages per
  window. Direct replies and proactive pushes share one ledger
  (``keepalive-window.json``); replies are counted by ilink.py.
- Sends #7/#8/#9 (limit-3/-2/-1) get a reply-reminder suffix
  with the remaining count (3/2/1).
- After 9 sends with no owner reply, further pushes are queued
  and merged (only the latest summary is kept, exit 4); the 10th
  push is never spent. keepalive_prefilter.py flushes the queue
  when the owner next messages the bot.
- A failed send is logged and never blindly retried.

Configuration (environment):
  ILINK_HOME            dir containing ilink.py (default: repo root)
  ILINK_DATA_DIR        bridge data dir (default: $ILINK_HOME/data)
  ILINK_PYTHON          python interpreter (default: python3)
  ILINK_ENV_FILE        optional env file to source (proxy vars)
  ILINK_PROACTIVE_LIMIT outbound quota per window (default: 10)
"""
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ILINK_HOME = Path(os.environ.get(
    "ILINK_HOME", SCRIPT_DIR.parent.parent))
DATA = Path(os.environ.get("ILINK_DATA_DIR", ILINK_HOME / "data"))
STATE = DATA / "keepalive-window.json"
FAILURE_LOG = DATA / "failure.log"
LIMIT = int(os.environ.get("ILINK_PROACTIVE_LIMIT", "10"))
SEND_MAX = max(1, LIMIT - 1)  # never spend the last push
SUFFIX = {
    LIMIT - 3: "（请回我一次，剩余3次）",
    LIMIT - 2: "（请回我一次，剩2次）",
    LIMIT - 1: "（请回我一次，剩1次）",
}


def load_state():
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(STATE.parent), prefix=".win-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, STATE)


def used_count(state):
    try:
        return int(state.get("consecutive_outbound",
                             state.get("proactive_used", 0)))
    except Exception:
        return 0


def child_env():
    env = dict(os.environ)
    env["ILINK_DATA_DIR"] = str(DATA)
    env_file = os.environ.get("ILINK_ENV_FILE")
    if env_file and Path(env_file).exists():
        for line in Path(env_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env


def main(argv):
    to, text = "", ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "send":
            i += 1
        elif a == "--binding":
            i += 2
        elif a == "--to":
            to = argv[i + 1] if i + 1 < len(argv) else ""
            i += 2
        elif a == "--text":
            val = argv[i + 1] if i + 1 < len(argv) else ""
            text = sys.stdin.read() if val == "-" else val
            i += 2
        else:
            i += 1
    if not to or not text:
        print("usage: wx-send-shim.sh send --to <user_id> --text -|<text>",
              file=sys.stderr)
        return 2

    DATA.mkdir(parents=True, exist_ok=True)
    lock_fh = open(DATA / ".keepalive-window.lock", "w")
    fcntl.flock(lock_fh, fcntl.LOCK_EX)
    state = load_state()
    used = used_count(state)

    if used >= SEND_MAX:
        state["queued_summary"] = {"to": to, "text": text,
                                   "queued_at": time.time()}
        state["proactive_used"] = state["consecutive_outbound"] = used
        save_state(state)
        print(f"queued: outbound {used}/{SEND_MAX}, latest summary kept",
              file=sys.stderr)
        return 4

    send_no = used + 1
    suffix = SUFFIX.get(send_no)
    body = text.rstrip("\n")
    if suffix and suffix not in body:
        body = body + "\n" + suffix

    python = os.environ.get("ILINK_PYTHON", "python3")
    proc = subprocess.run(
        [python, str(ILINK_HOME / "ilink.py"), "proactive", to, "-"],
        input=body, capture_output=True, text=True,
        env=child_env(), timeout=120)
    if proc.returncode != 0:
        out = (proc.stdout + proc.stderr).strip()
        print(f"send-failed: {out}", file=sys.stderr)
        with open(FAILURE_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} "
                     f"send-failed to={to} rc={proc.returncode} {out}\n")
        return proc.returncode or 1

    state["proactive_used"] = state["consecutive_outbound"] = send_no
    save_state(state)
    print("sent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
