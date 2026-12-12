#!/bin/sh
# Same host, repository and bind-mounted dist as tidewatch-web.
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH="src:data/report-runtime/python"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/data/report-runtime/browsers"
if [ -r config/report-runtime.local ]; then
  . ./config/report-runtime.local
fi
report_source=${TIDEWATCH_REPORT_SOURCE_ROOT:-$PWD}

if [ "${1:-}" = "--auto" ]; then
  exec 9>data/report-studio-cron.lock
  flock -n 9 || exit 0
  day=$(python3 -c 'from tidewatch.calendar import is_trading_day; from tidewatch.utils import now_beijing; n=now_beijing(); print(n.date().isoformat() if n.hour>=15 and is_trading_day(n.date()) else "")')
  [ -n "$day" ] || exit 0
  # Existing idempotent intake tasks. A provider failure does not suppress the partial report.
  if [ "${TIDEWATCH_REPORT_REFRESH_INPUTS:-1}" = 1 ]; then
    sides=$(python3 -c 'import sqlite3,sys; db=sqlite3.connect("file:data/tidewatch.db?mode=ro",uri=True); print(db.execute("select count(distinct side) from lhb_record where trade_date=? and side in (?,?)",(sys.argv[1],"buy","sell")).fetchone()[0])' "$day")
    if [ "$sides" != 2 ]; then
      timeout 180 python3 -m tidewatch.cli run --stage lhb --date "$day" --force || echo "龙虎榜未补齐 $day"
    fi
    PYTHONPATH="$report_source/src:$PWD/data/report-runtime/python" timeout 45 python3 -c '
import sys
from tidewatch.datasource.eastmoney import EastmoneySource
from tidewatch.http import HttpClient
EastmoneySource(HttpClient(retries=2, timeout=6, daily_max_requests=8, raw_dir="data/raw")).lhb_daily_summary(sys.argv[1])
' "$day" || echo "龙虎榜证券名称归档未补齐 $day"
    timeout 420 python3 -m tidewatch.cli run --stage sectors --category concept --top 96 --date "$day" || echo "题材未补齐 $day"
  fi
fi
# The report renderer can follow the clean GitHub checkout while intake uses the live runtime.
export PYTHONPATH="$report_source/src:$PWD/data/report-runtime/python"
exec timeout 240 python3 -m tidewatch.report_studio \
  --database "$PWD/data/tidewatch.db" --radar-history "$PWD/dist/radar/history" \
  --out "$PWD/dist/reports" --archive "$PWD/data/reports" \
  --echarts "$PWD/data/report-runtime/node_modules/echarts/dist/echarts.min.js" "$@"
