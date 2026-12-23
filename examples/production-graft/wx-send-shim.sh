#!/usr/bin/env bash
# wx-bot-compatible proactive send shim (production graft).
#
# Existing cron jobs written for the old wx-bot bridge keep working
# unchanged; point them at this script instead of the wx-bot binary:
#
#   wx-send-shim.sh send --binding muse --to <user_id> --text - <<'EOF'
#   message body
#   EOF
#
# Why a shim at all: iLink proactive pushes ride on the cached
# context_token, whose window is roughly 24h from the owner's last inbound
# message, with roughly 10 proactive pushes per window. Burning through
# the quota silently breaks later, more important pushes, so this shim
# keeps a ledger (keepalive-window.json, reset by keepalive_prefilter.py
# when the daily 「保活」 arrives):
#   - at limit-1 used: warn on stderr, still send
#   - at limit used:   refuse, exit 3, do not call the bridge
# A failed send exits non-zero, appends one line to failure.log, and is
# never retried here — the caller surfaces the body in the main chat
# instead (a blind retry can double-deliver; see README 防重复发送).
#
# Configuration (environment):
#   ILINK_HOME            dir containing ilink.py   (default: repo root,
#                         i.e. two levels above this script)
#   ILINK_DATA_DIR        bridge data dir           (default: $ILINK_HOME/data)
#   ILINK_PYTHON          python interpreter        (default: python3)
#   ILINK_ENV_FILE        optional env file to source (e.g. proxy vars;
#                         systemd/cron do not inherit your shell env)
#   ILINK_PROACTIVE_LIMIT pushes per window         (default: 10)
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ILINK_HOME="${ILINK_HOME:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
export ILINK_DATA_DIR="${ILINK_DATA_DIR:-$ILINK_HOME/data}"
ILINK_PYTHON="${ILINK_PYTHON:-python3}"
LIMIT="${ILINK_PROACTIVE_LIMIT:-10}"

if [ -n "${ILINK_ENV_FILE:-}" ] && [ -f "$ILINK_ENV_FILE" ]; then
  set -a; . "$ILINK_ENV_FILE"; set +a
fi

TO=""; TEXT=""
while [ $# -gt 0 ]; do
  case "$1" in
    send) shift ;;
    --binding) shift 2 ;;
    --to) TO="${2:-}"; shift 2 ;;
    --text) if [ "${2:-}" = "-" ]; then TEXT="$(cat)"; else TEXT="${2:-}"; fi; shift 2 ;;
    *) shift ;;
  esac
done

if [ -z "$TO" ] || [ -z "$TEXT" ]; then
  echo "usage: wx-send-shim.sh send --to <user_id> --text -|<text>" >&2
  exit 2
fi

mkdir -p "$ILINK_DATA_DIR"
WIN="$ILINK_DATA_DIR/keepalive-window.json"

# Serialize check + send + ledger increment so two cron jobs firing in the
# same minute cannot both pass the quota check. Proactive pushes are rare
# and short, so holding the lock across the send is the simple correct
# choice. Without flock, fall back to unlocked (still correct sequentially).
if command -v flock >/dev/null 2>&1; then
  exec 9>"$ILINK_DATA_DIR/.keepalive-window.lock"
  flock 9
fi

USED="$("$ILINK_PYTHON" -c "
import json, sys
try:
    print(int(json.load(open(sys.argv[1])).get('proactive_used', 0)))
except Exception:
    print(0)
" "$WIN" 2>/dev/null || echo 0)"

if [ "$USED" -ge "$LIMIT" ]; then
  echo "quota-exhausted: proactive $USED/$LIMIT in current context window" >&2
  echo "$(date -Is) quota-exhausted to=$TO" >> "$ILINK_DATA_DIR/failure.log"
  exit 3
fi
[ "$USED" -ge $((LIMIT - 1)) ] && echo "quota-warning: proactive $USED/$LIMIT" >&2

OUT="$(printf '%s' "$TEXT" | "$ILINK_PYTHON" "$ILINK_HOME/ilink.py" proactive "$TO" - 2>&1)"
RC=$?
if [ $RC -ne 0 ]; then
  echo "send-failed: $OUT" >&2
  echo "$(date -Is) send-failed to=$TO rc=$RC $OUT" >> "$ILINK_DATA_DIR/failure.log"
  exit $RC
fi

"$ILINK_PYTHON" -c "
import json, os, sys, tempfile
path = sys.argv[1]
try:
    data = json.load(open(path))
    if not isinstance(data, dict):
        data = {}
except Exception:
    data = {}
data['proactive_used'] = int(data.get('proactive_used', 0)) + 1
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)))
with os.fdopen(fd, 'w') as fh:
    json.dump(data, fh)
os.replace(tmp, path)
" "$WIN"

echo sent
