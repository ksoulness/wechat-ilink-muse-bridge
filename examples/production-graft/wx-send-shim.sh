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
# All counting rules live in wx_send.py (see docs/wechat-rules.md):
# sends #7/#8/#9 carry a reply-reminder suffix with the remaining
# count; after 9 sends with no owner reply, further pushes queue
# and merge (exit 4, latest summary kept) and the 10th push is
# never spent. A failed send exits non-zero, appends to
# failure.log, and is never retried here.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "${ILINK_PYTHON:-python3}" "$SCRIPT_DIR/wx_send.py" "$@"
