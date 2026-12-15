#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH=src
umask 077
exec 9>data/ops.lock
flock -n 9 || exit 0
rc=0
# A single bounded daily attempt, only on an eligible exchange session.
if [ "$(date +%H)" = "19" ] && python3 -c 'from tidewatch.calendar import is_trading_day_today; raise SystemExit(not is_trading_day_today())'; then
    if timeout 210 python3 -m tidewatch.cli run --stage stocks; then
        python3 scripts/publish_stocks.py || rc=1
    else
        rc=1
    fi
fi
python3 -m tidewatch.cli sync-close --apply || rc=1
python3 -m tidewatch.cli monitor || rc=1
exit "$rc"
