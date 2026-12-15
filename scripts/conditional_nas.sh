#!/bin/sh
# Daily public close study. No runtime broker access.
set -eu
umask 077
cd "$(dirname "$0")/.."
export PYTHONPATH=src
export PATH=/usr/local/bin:/usr/bin:/bin
dir=data/conditional
mkdir -p "$dir"
exec 9>"$dir/refresh.lock"
flock -n 9 || exit 0
if [ "${1:-}" != --render-only ]; then
    python3 -m tidewatch.lab_collect
fi
python3 -m tidewatch.lab_export > "$dir/input.tmp"
python3 ../quant-lab/backend/research/conditional_returns.py < "$dir/input.tmp" > "$dir/result.tmp"
python3 -m tidewatch.lab_page < "$dir/result.tmp" > "$dir/index.tmp"
version=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])' < "$dir/result.tmp")
mkdir -p "$dir/reports/$version"
for name in input result; do
    gzip -c "$dir/$name.tmp" > "$dir/reports/$version/$name.json.gz"
done
gateway=tidewatch-research-gateway
docker exec -i "$gateway" sh -ec 'cat > /gateway/lab.next && chmod 644 /gateway/lab.next && mv /gateway/lab.next /gateway/lab.html' < "$dir/index.tmp"
echo "$(date -Iseconds) published $version"
