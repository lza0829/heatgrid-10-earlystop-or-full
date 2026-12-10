#!/usr/bin/env bash
set -uo pipefail
# 双槽邻签串跑：槽甲 slot_a_baseline / 槽乙 slot_b_neighbor 各出一份截面，
# 逐槽断言 OK=1，并打印每槽自己的步数旁读与中行样点（SLOT_*_STEPS / SLOT_*_MIDROW），
# 供“并排另一槽的步数展示与截面不得被串”互证。
# 本脚本只读写 data/runs/slot_a.csv、data/runs/slot_b.csv 与 data/runs/dual/*.log，
# 绝不触碰两个槽的夹具输入表（边壁/格规/热斑）。
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export HEATGRID_ROOT="$ROOT"
A="${1:-$ROOT/data/fixtures/slot_a_baseline}"
B="${2:-$ROOT/data/fixtures/slot_b_neighbor}"
BIN="${HEATGRID_NORMAL_BIN:-$ROOT/build/normal/heat_solve}"
OUT_A="$ROOT/data/runs/slot_a.csv"
OUT_B="$ROOT/data/runs/slot_b.csv"
LOGDIR="$ROOT/data/runs/dual"
mkdir -p "$ROOT/data/runs" "$LOGDIR"

if [[ ! -x "$BIN" ]]; then
  echo "SLOT_DUAL_FAIL missing binary: $BIN"
  exit 2
fi

slot_midrow () {
  # 中行样点（与 harness/early_stop.py::midrow_sample 同口径）：取中行，按 nx/8 步长抽 8 点。
  local csv="$1"
  [[ -s "$csv" ]] || { echo ""; return; }
  python3 -I - "$csv" <<'PY'
import sys
rows = [ln.strip() for ln in open(sys.argv[1], encoding="utf-8") if ln.strip()]
if not rows:
    print(""); raise SystemExit
row = rows[len(rows)//2].split(",")
stride = max(1, len(row)//8)
vals = [row[i] for i in range(0, len(row), stride)][:8]
print(",".join(f"{float(v):.6g}" for v in vals))
PY
}

run_slot () {
  local marker="$1"
  local dir="$2"
  local out="$3"
  local log="$LOGDIR/${marker,,}.log"
  local cap code ok=0 steps=0
  cap="$(tr -d '[:space:]' < "$dir/err_cap.txt")"
  steps="$(awk '$1=="steps"{print $2}' "$dir/grid_spec.txt")"
  : > "$log"
  rm -f "$out"
  "$BIN" \
    "$dir/grid_spec.txt" "$dir/boundary.txt" "$dir/sources.txt" \
    "$dir/reference.csv" "$out" "$cap" >>"$log" 2>&1
  code=$?
  if [[ "$code" -eq 0 ]] && grep -q '^OK=1' "$log" && [[ -s "$out" ]]; then
    ok=1
  fi
  echo "SLOT_${marker}_OK=$ok rc=$code fixture=$(basename "$dir")"
  echo "SLOT_${marker}_STEPS=$steps"
  echo "SLOT_${marker}_CSV=$out bytes=$(stat -c %s "$out" 2>/dev/null || echo 0)"
  echo "SLOT_${marker}_MIDROW=$(slot_midrow "$out")"
  grep -E '^(FINAL_FORM=|STEPS_RUN=|STEPS_TOTAL=|OK=|MAX_ABS_ERR=|ERR_CAP=|SUMMARY=)' "$log" || true
  if [[ "$ok" -eq 1 ]]; then return 0; fi
  return 1
}

A_OK=0
B_OK=0
run_slot A "$A" "$OUT_A" && A_OK=1 || true
run_slot B "$B" "$OUT_B" && B_OK=1 || true

if [[ "$A_OK" -eq 1 && "$B_OK" -eq 1 ]]; then
  echo "DUAL_SLOT_DONE a=$A b=$B"
  exit 0
fi
echo "DUAL_SLOT_FAIL a_ok=$A_OK b_ok=$B_OK"
exit 1
