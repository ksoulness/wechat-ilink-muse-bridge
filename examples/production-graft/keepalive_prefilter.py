#!/usr/bin/env python3
"""Inbound window reset + silent keepalive prefilter.

Production graft (see docs/wechat-rules.md): any owner inbound
message resets the roughly-24h iLink ``context_token`` push window
and the consecutive-outbound count. The exact text ``保活``
(typically sent daily by a scheduled job on another device) is
additionally silent: removed from the pending queue, no reply,
no agent wake. Anything else, including ``保活。``, is a real
message and stays queued.

After a reset, a queued summary (pushes held after 9 consecutive
outbound, see wx_send.py) is flushed once through the shim, so
only the latest merged summary is delivered. Inbound entries are
deduped by message id (``seen_inbound_ids``, last 50) so the same
pending batch seen on consecutive hook rounds resets only once.

Run on the pending queue file *before* the hook decides to wake:

    keepalive_prefilter.py <pending.json>     # prints filtered=N

A missing or corrupt queue file is not an error: prints
``filtered=0`` and exits 0, leaving quarantine/alerting to the hook.
"""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

KEEPALIVE_TEXT = "保活"
QUEUE_KEYS = ("msgs", "messages", "events")


def _atomic_write_json(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _entry_text(entry):
    if not isinstance(entry, dict):
        return ""
    for key in ("text", "content"):
        value = entry.get(key)
        if isinstance(value, str):
            return value.strip()
    return ""


def _entry_id(entry):
    if isinstance(entry, dict):
        for key in ("message_id", "msg_id", "id", "svr_id"):
            if entry.get(key) is not None:
                return str(entry[key])
        raw = json.dumps(
            {k: entry.get(k) for k in
             ("sender", "sender_id", "from", "ts", "time", "timestamp",
              "text", "content")},
            ensure_ascii=False, sort_keys=True)
        return "h:" + hashlib.sha256(raw.encode()).hexdigest()[:24]
    return "h:" + hashlib.sha256(str(entry).encode()).hexdigest()[:24]


def _flush_queued(state_path, queued):
    shim = os.environ.get(
        "WX_SEND_SHIM",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "wx-send-shim.sh"))
    proc = subprocess.run(
        ["bash", shim, "send", "--binding", "muse",
         "--to", queued["to"], "--text", "-"],
        input=queued["text"], capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        # Restore the queue; never lose the merged summary.
        try:
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
            if not isinstance(state, dict):
                state = {}
        except Exception:
            state = {}
        state.setdefault("queued_summary", queued)
        _atomic_write_json(state_path, state)
        print(f"queued flush failed rc={proc.returncode}", file=sys.stderr)


def filter_queue(path, state_path, now=None, flush=True):
    """Filter exact-keepalive entries; reset the window on new inbound.

    Returns the number of keepalive entries filtered.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return 0

    if isinstance(data, list):
        items, key = data, None
    elif isinstance(data, dict):
        key = next((k for k in QUEUE_KEYS if isinstance(data.get(k), list)),
                   None)
        if key is None:
            return 0
        items = data[key]
    else:
        return 0
    if not items:
        return 0

    kept = [it for it in items if _entry_text(it) != KEEPALIVE_TEXT]
    filtered = len(items) - len(kept)
    if filtered:
        if key is None:
            _atomic_write_json(path, kept)
        else:
            out = dict(data)
            out[key] = kept
            _atomic_write_json(path, out)

    state_dir = os.path.dirname(os.path.abspath(state_path))
    os.makedirs(state_dir, exist_ok=True)
    lock_fh = open(os.path.join(state_dir, ".keepalive-window.lock"), "w")
    fcntl.flock(lock_fh, fcntl.LOCK_EX)
    try:
        with open(state_path, encoding="utf-8") as fh:
            window = json.load(fh)
        if not isinstance(window, dict):
            window = {}
    except Exception:
        window = {}
    seen = list(window.get("seen_inbound_ids") or [])
    new_ids = [i for i in (_entry_id(it) for it in items) if i not in seen]
    queued = None
    if new_ids:
        stamp = time.time() if now is None else now
        window["last_inbound_at"] = stamp
        window["last_keepalive_ts"] = stamp
        window["proactive_used"] = 0
        window["consecutive_outbound"] = 0
        window["expiry_reminded_for_window_start"] = None
        window["seen_inbound_ids"] = (seen + new_ids)[-50:]
        queued = window.pop("queued_summary", None)
        _atomic_write_json(state_path, window)
    fcntl.flock(lock_fh, fcntl.LOCK_UN)
    lock_fh.close()

    if flush and queued and queued.get("to") and queued.get("text"):
        _flush_queued(state_path, queued)
    return filtered


def main(argv):
    if len(argv) != 2:
        print("usage: keepalive_prefilter.py <pending.json>", file=sys.stderr)
        return 2
    path = argv[1]
    data_dir = os.environ.get("ILINK_DATA_DIR") or os.path.dirname(
        os.path.abspath(path)
    )
    state = os.path.join(data_dir, "keepalive-window.json")
    print(f"filtered={filter_queue(path, state)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
