#!/usr/bin/env bash
set -euo pipefail
# 帽内校核单场入口（供双槽/批跑/多场次调用）。
#
# 普通夹具（无 early.txt）：仍比 reference.csv，规矩照旧。
# 早停夹具：由 harness/early_stop.py 的 ``resolve`` 子命令按“所听边”挑本次该比的
# 对照剖面——短程面比 reference_short.csv，满步面比 reference_full.csv，
# 并把所选听边上作为求解器第 8 参显式传入，保证调用即裁决。
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export HEATGRID_ROOT="$ROOT"
FIX="${1:-$ROOT/data/fixtures}"
OUT="${2:-$ROOT/data/runs/cap_out.csv}"
BIN="${HEATGRID_NORMAL_BIN:-$ROOT/build/normal/heat_solve}"
CAP="$(tr -d '[:space:]' < "$FIX/err_cap.txt")"

RESOLVED="$(python3 -I "$ROOT/harness/early_stop.py" resolve "$FIX" 2>/dev/null || true)"
FORM="$(printf '%s\n' "$RESOLVED" | awk -F= '$1=="EARLY_FORM"{print $2}')"
REF="$(printf '%s\n' "$RESOLVED" | awk -F= '$1=="REFERENCE"{sub($1"=","");print}' | sed 's/^REFERENCE=//')"
FACE="$(printf '%s\n' "$RESOLVED" | awk -F= '$1=="EARLY_FACE"{print $2}')"
REF="${REF:-$FIX/reference.csv}"
FORM="${FORM:-full}"
FACE="${FACE:-early_full}"
[[ -f "$REF" ]] || REF="$FIX/reference.csv"

echo "LISTEN_SIDE=$FACE"
echo "BASELINE_IDENTITY=$FORM"
echo "REFERENCE_FILE=$REF"
"$BIN" "$FIX/grid_spec.txt" "$FIX/boundary.txt" "$FIX/sources.txt" \
  "$REF" "$OUT" "$CAP" "$FACE"
