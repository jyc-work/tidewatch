#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH="src:data/report-runtime/python"
mkdir -p data/regulatory
exec 9>data/regulatory/refresh.lock
flock -n 9 || exit 0
if [ "${1:-}" = "--auto" ]; then
  day=$(python3 -c 'from tidewatch.calendar import is_trading_day; from tidewatch.utils import now_beijing; n=now_beijing(); print(n.date().isoformat() if n.hour >= 15 and is_trading_day(n.date()) else "")')
  [ -n "$day" ] || exit 0
  set -- --date "$day"
fi
exec timeout 280 python3 -m tidewatch.regulatory_radar "$@"
