#!/usr/bin/env python3
"""Silent keepalive prefilter for the Muse hook pending queue.

Production graft (see docs/production-fusion.md): the owner sends the exact
text ``保活`` once a day (typically from a scheduled job on another device).
That inbound message refreshes the iLink ``context_token`` window, which is
what makes proactive pushes possible for roughly the next 24 hours. It is
not a conversation turn, so it must not wake the agent or get a reply.

Run this on the pending queue file *before* the hook decides to wake:

    keepalive_prefilter.py <pending.json>     # prints filtered=N

Behaviour:
- Only an exact ``保活`` (after stripping whitespace) is filtered. Anything
  else, including ``保活。`` or ``保活一下``, stays queued as a real message.
- Filtered entries are removed from the queue atomically; the rest of the
  queue object is preserved untouched.
- ``keepalive-window.json`` in ``ILINK_DATA_DIR`` (or next to the queue file
  when the env var is unset) is updated atomically: ``last_keepalive_ts``
  is stamped and ``proactive_used`` resets to 0, which is the ledger
  ``wx-send-shim.sh`` counts proactive pushes against.
- A missing or corrupt queue file is not an error: prints ``filtered=0``
  and exits 0, leaving quarantine/alerting to the hook itself.
"""
import json
import os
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


def filter_queue(path, state_path, now=None):
    """Remove exact-keepalive entries from the queue at *path*.

    Returns the number filtered. Updates the window ledger at *state_path*
    only when at least one entry was filtered.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return 0

    if isinstance(data, list):
        items, key = data, None
    elif isinstance(data, dict):
        key = next((k for k in QUEUE_KEYS if isinstance(data.get(k), list)), None)
        if key is None:
            return 0
        items = data[key]
    else:
        return 0

    kept = [it for it in items if _entry_text(it) != KEEPALIVE_TEXT]
    filtered = len(items) - len(kept)
    if not filtered:
        return 0

    if key is None:
        _atomic_write_json(path, kept)
    else:
        out = dict(data)
        out[key] = kept
        _atomic_write_json(path, out)

    window = {}
    try:
        with open(state_path, encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            window = loaded
    except Exception:
        pass
    window["last_keepalive_ts"] = time.time() if now is None else now
    window["proactive_used"] = 0
    _atomic_write_json(state_path, window)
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
